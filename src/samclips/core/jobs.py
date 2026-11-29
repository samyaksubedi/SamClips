"""
core/jobs.py — a tiny job queue stored in SQLite.

    enqueue("process_source", {"source_id": 3})   → adds a row to the jobs table
    @job_handler("process_source")                → registers the function that does the work
    run_worker()                                  → loop: take next job, run it, mark done/failed

Features: priorities, retries with back-off, and a long pause (not a failure) when the
Claude plan limit is hit, so work continues automatically after the limit resets.
"""

import logging
import time
import traceback
from collections.abc import Callable
from datetime import UTC, timedelta
from typing import Any

from sqlalchemy import select

from samclips.core.claude import ClaudeLimitError
from samclips.core.db import session_scope
from samclips.core.models import Job, utcnow
from samclips.core.ytdlp import RateLimitedError

log = logging.getLogger(__name__)


class PermanentError(RuntimeError):
    """A job error that retrying can't fix (private/deleted video, missing file, bad link)."""


# Registry: job type name → function(payload) that performs the work
_HANDLERS: dict[str, Callable[[dict[str, Any]], None]] = {}

# How long to wait before retrying after a Claude usage-limit error
CLAUDE_LIMIT_PAUSE = timedelta(minutes=30)


def job_handler(job_type: str) -> Callable[[Callable[[dict[str, Any]], None]], Callable[[dict[str, Any]], None]]:
    """Decorator that registers a function as the handler for `job_type`."""

    def decorator(func: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
        _HANDLERS[job_type] = func
        return func

    return decorator


def enqueue(
    job_type: str,
    payload: dict[str, Any],
    priority: int = 0,
    max_attempts: int = 3,
    run_after=None,  # noqa: ANN001
) -> int:
    """Add a job to the queue and return its id (`run_after` = a datetime to start it no earlier than)."""
    with session_scope() as s:
        job = Job(type=job_type, payload=payload, priority=priority, max_attempts=max_attempts)
        if run_after is not None:
            job.run_after = run_after.astimezone(UTC).replace(tzinfo=None)
        s.add(job)
        s.flush()  # flush so the database assigns the id
        return job.id


# Jobs that FINISH something already started, so they run even while paused: a post that just went
# live must still be submitted within 30 min (Content Rewards) — pausing must never cut that in half
FOLLOW_UP_JOBS = ("submit_post",)


def _claim_next_job(only: tuple[str, ...] | None = None) -> Job | None:
    """Pick the most important job that is ready to run and mark it as running (`only` = these types)."""
    with session_scope() as s:
        # Highest priority first, then oldest first; only jobs whose run_after has passed
        query = select(Job).where(Job.status == "queued", Job.run_after <= utcnow())
        if only:
            query = query.where(Job.type.in_(only))
        job = s.scalars(query.order_by(Job.priority.desc(), Job.id.asc()).limit(1)).first()
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        return job


def _finish(
    job_id: int, *, error: str | None = None, retry_in: timedelta | None = None, count_attempt: bool = True
) -> None:
    """Mark a job done, failed, or queued again for a retry."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            return
        # Success → done
        if error is None:
            job.status, job.error = "done", None
            return
        job.error = error[-4000:]
        # Usage-limit pause doesn't use up one of the retry attempts
        if not count_attempt:
            job.attempts -= 1
        # Retry if attempts are left, otherwise give up
        if retry_in is not None and job.attempts < job.max_attempts:
            job.status = "queued"
            job.run_after = utcnow() + retry_in
        else:
            job.status = "failed"
            # Tell the user (last line of the error is the readable part)
            reason = error.strip().splitlines()[-1][:300] if error.strip() else "unknown error"
            _alert(_messages().job_failed(job.id, job.type, reason))


def _messages():  # noqa: ANN202 - lazy import (services import core, not the other way at load time)
    from samclips.services.notify import messages

    return messages


def _alert(text: str, key: str | None = None) -> None:
    """Telegram alert; repeated pause alerts at most once an hour. Never breaks the job loop."""
    try:
        from samclips.services.notify.telegram import notify

        notify(text, key=key, cooldown_sec=3600 if key else 0)
    except Exception:  # pragma: no cover - alerts are best-effort
        log.debug("alert failed", exc_info=True)


def run_job(job: Job) -> None:
    """Execute one claimed job with error handling + retry rules."""
    handler = _HANDLERS.get(job.type)
    if handler is None:
        _finish(job.id, error=f"No handler registered for job type '{job.type}'")
        return

    log.info("Job #%d %s started (attempt %d)", job.id, job.type, job.attempts)
    try:
        handler(job.payload)
        _finish(job.id)
        log.info("Job #%d %s done", job.id, job.type)
    except ClaudeLimitError as exc:
        # Plan limit: wait and retry, don't burn an attempt
        from samclips.config import get_settings

        settings = get_settings()
        # Claude with the Codex backup on → reaching here means both are limited
        provider = "both" if settings.ai_provider == "claude" and settings.codex_fallback else settings.ai_provider
        log.warning("Job #%d paused: %s limit (%s). Retrying in %s", job.id, provider, exc, CLAUDE_LIMIT_PAUSE)
        _alert(_messages().paused(provider), key=f"{provider}_limit")
        _finish(job.id, error=str(exc), retry_in=CLAUDE_LIMIT_PAUSE, count_attempt=False)
    except RateLimitedError as exc:
        # YouTube's bot wall: wait and retry like a Claude limit (don't burn an attempt)
        log.warning("Job #%d paused: YouTube rate limit (%s). Retrying in %s", job.id, exc, CLAUDE_LIMIT_PAUSE)
        _alert(_messages().paused("youtube"), key="yt_limit")
        _finish(job.id, error=str(exc), retry_in=CLAUDE_LIMIT_PAUSE, count_attempt=False)
    except PermanentError as exc:
        # Will never succeed (private/deleted video, unsupported link, missing file) → fail now, no retries
        log.error("Job #%d %s failed permanently: %s", job.id, job.type, exc)
        _finish(job.id, error=str(exc))
    except Exception:
        # Any other error: retry with growing back-off (2, 4, 8 ... minutes)
        tb = traceback.format_exc()
        log.error("Job #%d %s failed:\n%s", job.id, job.type, tb)
        _finish(job.id, error=tb, retry_in=timedelta(minutes=2**job.attempts))


def requeue_interrupted() -> int:
    """
    Jobs left "running" by a crash / killed worker (only one worker runs at a time) go back in
    the queue. The steps they finished are kept (sources resume: no second download/transcription).
    """
    with session_scope() as s:
        stuck = s.scalars(select(Job).where(Job.status == "running")).all()
        for job in stuck:
            job.status = "queued"
    if stuck:
        log.warning("Re-queued %d job(s) interrupted by a crash", len(stuck))
    return len(stuck)


def run_worker(poll_seconds: float = 2.0, once: bool = False) -> None:
    """
    Main worker loop: keep taking jobs until stopped (Ctrl+C).

    Args:
        poll_seconds: how long to sleep when the queue is empty
        once:         stop when the queue is empty (useful for testing)
    """
    # Import handlers so their @job_handler decorators register them
    from samclips.services import compilation as _compilation  # noqa: F401 - registers make_compilation
    from samclips.services import pipeline
    from samclips.services import viral as _viral  # noqa: F401 - registers viral_example
    from samclips.services.indexer import service as _indexer  # noqa: F401 - registers index_run
    from samclips.services.posting import deleter as _deleter  # noqa: F401 - registers delete_clip_everywhere
    from samclips.services.posting import publisher
    from samclips.services.scout import brief as _brief  # noqa: F401 - registers campaign_brief/join jobs
    from samclips.services.scout import service as scout
    from samclips.services.tracker import service as tracker  # registers track_posts
    from samclips.services.tracker import summary as daily

    log.info("Worker started. Handlers: %s", ", ".join(sorted(_HANDLERS)))
    requeue_interrupted()
    from samclips.core import control
    from samclips.core.resources import check_ram

    # "Creator of a joined campaign is live?" → Telegram [Record] — its own thread, so long jobs never delay it
    from samclips.services.live import campaign_watch

    campaign_watch.start_thread()
    last_ram_check = 0.0
    last_cleanup = 0.0
    while True:
        paused = control.is_paused()
        # Low-RAM alert (Telegram), checked about once a minute
        if time.time() - last_ram_check > 60:
            last_ram_check = time.time()
            control.beat("worker")  # for Telegram /status ("worker running?")
            check_ram("worker")
            # Daily Telegram summary at the configured hour (sent even while paused)
            try:
                daily.send_if_due()
            except Exception:
                log.exception("Daily summary failed")
            if not paused:
                # Campaign Scout every few hours (needs the logged-in `hub` bot browser)
                try:
                    scout.schedule_if_due()
                except Exception:
                    log.exception("Could not schedule the campaign scan")
                # Scheduled posts whose time has come → publish jobs (one at a time, browser/API)
                try:
                    publisher.queue_due()
                except Exception:
                    log.exception("Could not queue due posts")
                # Posts whose views are due to be read (tracker, PLAN 6h)
                try:
                    tracker.schedule_if_due()
                except Exception:
                    log.exception("Could not schedule post tracking")
            # Once an hour: free the disk space of clips rejected over a week ago
            if time.time() - last_cleanup > 3600:
                last_cleanup = time.time()
                try:
                    pipeline.cleanup_rejected_files()
                except Exception:
                    log.exception("Rejected-clip cleanup failed")
                # Braked accounts that stayed healthy for a week get +1 post a day back
                try:
                    from samclips.services.posting import limits

                    limits.raise_caps()
                except Exception:
                    log.exception("Posting-limit raise failed")
                # Clip budget: Review clips nobody approved in 48 h (or whose campaign ended) expire
                try:
                    from samclips.services.posting import budget

                    budget.expire_stale()
                except Exception:
                    log.exception("Clip expiry failed")
                # Disk: finished videos' files + old Studio preview copies (services/upkeep.py)
                from samclips.services import upkeep

                upkeep.run_hourly()
                # Creator Playbooks older than a week are rebuilt from the latest posts + reviews
                try:
                    from samclips.services import playbook

                    playbook.rebuild_due()
                except Exception:
                    log.exception("Playbook rebuild failed")
        # Paused from Telegram (/pause): take no new jobs until /resume
        # Paused: no NEW work — only follow-ups of something already live (a post's submission)
        job = _claim_next_job(FOLLOW_UP_JOBS) if paused else _claim_next_job()
        if job is None:
            if once:
                return
            time.sleep(poll_seconds)
            continue
        run_job(job)
