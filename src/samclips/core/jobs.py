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


_last_turn: dict[str, str] = {}  # lane → whose video went last (fair turns between creators/campaigns)


def _turn_key(s, job: Job) -> str:  # noqa: ANN001
    """Whose work a clipping job is: the video's campaign, else its creator ('' = unknown)."""
    if job.type != "process_source":
        return ""
    from samclips.core.models import Source

    src = s.get(Source, int((job.payload or {}).get("source_id") or 0))
    if src is None:
        return ""
    try:
        from samclips.services.pipeline import load_options

        cid = load_options(src.id).get("campaign_id")
    except Exception:  # options unreadable → creator only
        cid = None
    return f"campaign:{cid}" if cid else f"creator:{src.creator_slug or ''}"


def _claim_next_job(
    only: tuple[str, ...] | None = None, exclude: tuple[str, ...] | None = None, lane: str = "all"
) -> Job | None:
    """
    Pick the most important job that is ready to run and mark it as running.
    `only` / `exclude` = job types (a lane's share of the queue, core/lanes.py).
    The claim is ATOMIC (a conditional UPDATE): with several lane processes, two can never take the
    same job. Among jobs of the same top priority, the clipping lane takes turns between campaigns /
    creators, so one big VOD batch can't make every other video wait (PLAN A: fair between campaigns).
    """
    from sqlalchemy import update

    with session_scope() as s:
        # Highest priority first, then oldest first; only jobs whose run_after has passed
        query = select(Job).where(Job.status == "queued", Job.run_after <= utcnow())
        if only:
            query = query.where(Job.type.in_(only))
        if exclude:
            query = query.where(Job.type.not_in(exclude))
        candidates = s.scalars(query.order_by(Job.priority.desc(), Job.id.asc()).limit(15)).all()
        if not candidates:
            return None
        top = [j for j in candidates if j.priority == candidates[0].priority]
        if lane == "clipping" and len(top) > 1:
            last = _last_turn.get(lane)
            keyed = [(j, _turn_key(s, j)) for j in top]
            other = [jk for jk in keyed if jk[1] != last]
            ordered = other + [jk for jk in keyed if jk not in other]
        else:
            ordered = [(j, "") for j in top] + [(j, "") for j in candidates if j not in top]
        for job, key in ordered:
            claimed = s.execute(
                update(Job).where(Job.id == job.id, Job.status == "queued")
                .values(status="running", attempts=Job.attempts + 1)
            ).rowcount  # fmt: skip
            if claimed == 1:
                s.flush()
                s.refresh(job)
                if key:
                    _last_turn[lane] = key
                return job
        return None  # another lane process took them first — try again on the next loop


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


def requeue_interrupted(lane: str = "all") -> int:
    """
    Jobs left "running" by a crash / killed worker go back in the queue — only THIS lane's job types
    (each lane runs one job at a time, so a "running" job of its own lane at start-up was cut off; the
    other lanes' running jobs are really running). Finished steps are kept (sources resume).
    """
    from samclips.core.lanes import types_for

    only, exclude = types_for(lane)
    with session_scope() as s:
        query = select(Job).where(Job.status == "running")
        if only:
            query = query.where(Job.type.in_(only))
        if exclude:
            query = query.where(Job.type.not_in(exclude))
        stuck = s.scalars(query).all()
        for job in stuck:
            job.status = "queued"
    if stuck:
        log.warning("Re-queued %d job(s) interrupted by a crash (lane %s)", len(stuck), lane)
    return len(stuck)


def run_worker(poll_seconds: float = 2.0, once: bool = False, lane: str = "all", parent: int | None = None) -> None:
    """
    Main worker loop: keep taking jobs until stopped (Ctrl+C).

    Args:
        poll_seconds: how long to sleep when the queue is empty
        once:         stop when the queue is empty (useful for testing)
        lane:         all | clipping | posting | background (core/lanes.py); only "all" and
                      "background" run the periodic checks
        parent:       the supervisor's process id — this lane exits when it is gone
    """
    from samclips.core.lanes import parent_alive, runs_periodic, types_for, watch_parent

    only, exclude = types_for(lane)
    periodic = runs_periodic(lane)
    watch_parent(parent)  # lane of a supervisor → exits the moment the supervisor is gone
    # Import handlers so their @job_handler decorators register them (every lane registers all of them:
    # cheap, and a job is only ever claimed by the lane it belongs to)
    from samclips.services import compilation as _compilation  # noqa: F401 - registers make_compilation
    from samclips.services import pipeline as _pipeline  # noqa: F401 - process_source / render_moment / rerender_clip
    from samclips.services import viral as _viral  # noqa: F401 - registers viral_example
    from samclips.services.indexer import service as _indexer  # noqa: F401 - registers index_run
    from samclips.services.posting import deleter as _deleter  # noqa: F401 - registers delete_clip_everywhere
    from samclips.services.posting import publisher as _publisher  # noqa: F401 - registers publish_post
    from samclips.services.posting import submitter as _submitter  # noqa: F401 - registers submit_post
    from samclips.services.scout import brief as _brief  # noqa: F401 - registers campaign_brief/join jobs
    from samclips.services.scout import service as _scout  # noqa: F401 - registers scout_campaigns
    from samclips.services.tracker import service as _tracker  # noqa: F401 - registers track_posts

    log.info("Worker (lane %s) started. Handlers: %s", lane, ", ".join(sorted(_HANDLERS)))
    requeue_interrupted(lane)
    from samclips.core import control

    # "Creator of a joined campaign is live?" → Telegram [Record] — its own thread, so long jobs never
    # delay it (one process only: the one that runs the periodic checks)
    from samclips.services.live import campaign_watch

    if periodic:
        campaign_watch.start_thread()
    last_ram_check = 0.0
    last_cleanup = 0.0
    while True:
        paused = control.is_paused()
        # Low-RAM alert (Telegram), checked about once a minute
        if time.time() - last_ram_check > 60:
            last_ram_check = time.time()
            control.beat("worker")  # for Telegram /status ("worker running?") — any lane counts
            control.beat(f"worker_{lane}")
            if not parent_alive(parent):
                log.info("Lane %s: the supervisor is gone — stopping", lane)
                return
            if periodic:
                _every_minute(paused)
                # Once an hour: disk upkeep, clip expiry, posting-limit raises, playbooks
                if time.time() - last_cleanup > 3600:
                    last_cleanup = time.time()
                    _every_hour()
        # Paused from Telegram (/pause): no NEW work — only follow-ups of something already live
        # (a post's submission), and only the ones that belong to this lane
        if paused:
            follow = tuple(t for t in FOLLOW_UP_JOBS if (not only or t in only) and (not exclude or t not in exclude))
            job = _claim_next_job(follow, lane=lane) if follow else None
        else:
            job = _claim_next_job(only, exclude, lane=lane)
        if job is None:
            if once:
                return
            time.sleep(poll_seconds)
            continue
        run_job(job)


def _every_minute(paused: bool) -> None:
    """The checks that run once a minute in ONE process (lane "background" or "all")."""
    from samclips.core.resources import check_ram
    from samclips.services.posting import publisher
    from samclips.services.scout import service as scout
    from samclips.services.tracker import service as tracker
    from samclips.services.tracker import summary as daily

    check_ram("worker")
    # Daily Telegram summary at the configured hour (sent even while paused)
    try:
        daily.send_if_due()
    except Exception:
        log.exception("Daily summary failed")
    if paused:
        return
    # Campaign Scout every few hours (needs the logged-in `hub` bot browser)
    try:
        scout.schedule_if_due()
    except Exception:
        log.exception("Could not schedule the campaign scan")
    # Scheduled posts whose time has come → publish jobs (the posting lane runs them)
    try:
        publisher.queue_due()
    except Exception:
        log.exception("Could not queue due posts")
    # Posts whose views are due to be read (tracker, PLAN 6h)
    try:
        tracker.schedule_if_due()
    except Exception:
        log.exception("Could not schedule post tracking")
    # A2: watched creators' new long uploads → Telegram (throttled to upload_alerts_min inside)
    try:
        from samclips.services import automation

        automation.check_uploads()
    except Exception:
        log.exception("Upload alerts failed")


def _every_hour() -> None:
    """The hourly upkeep (one process only). Each step on its own: one failing never stops the rest."""
    from samclips.services import automation, pipeline, playbook, upkeep
    from samclips.services.posting import budget, limits

    steps = (
        ("Rejected-clip cleanup", pipeline.cleanup_rejected_files),  # files of clips rejected > 7 days ago
        ("Posting-limit raise", limits.raise_caps),  # braked accounts healthy for a week: +1 a day
        ("Clip expiry", budget.expire_stale),  # Review clips nobody approved in 48 h / campaign ended
        ("Disk upkeep", upkeep.run_hourly),  # finished videos' files, old Studio preview copies
        ("Playbook rebuild", playbook.rebuild_due),  # Creator Playbooks older than a week
        ("Budget guard", automation.guard_budgets),  # A4: spent / ended campaigns get no more posts
        ("Repost winners", automation.repost_winners),  # A6: big hits go to their other platforms
    )
    for name, step in steps:
        try:
            step()
        except Exception:
            log.exception("%s failed", name)