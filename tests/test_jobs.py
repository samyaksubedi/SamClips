"""
tests/test_jobs.py — job queue retry rules, on a throw-away database (never the real one).

    normal error        → retried later (attempt used)
    PermanentError      → failed at once, no retries (private video, missing file, ...)
    RateLimitedError    → paused ~30 min, attempt NOT used (YouTube bot wall)
"""

import pytest

from samclips import config
from samclips.core import db, jobs
from samclips.core.ytdlp import RateLimitedError


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Point SamClips at an empty data folder for this test, then restore everything."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _run_with(handler_exc: Exception | None) -> dict:
    """Register a handler that raises `handler_exc` (or succeeds), run one job, return its row."""

    def handler(_payload: dict) -> None:
        if handler_exc:
            raise handler_exc

    jobs._HANDLERS["test_job"] = handler
    job_id = jobs.enqueue("test_job", {}, max_attempts=3)
    job = jobs._claim_next_job()
    jobs.run_job(job)
    with db.session_scope() as s:
        row = s.get(jobs.Job, job_id)
        return {"status": row.status, "attempts": row.attempts, "error": row.error or ""}


def test_success(temp_db) -> None:  # noqa: ANN001
    """A job that works is done."""
    assert _run_with(None)["status"] == "done"


def test_normal_error_is_retried(temp_db) -> None:  # noqa: ANN001
    """An ordinary crash goes back in the queue for a later retry."""
    row = _run_with(RuntimeError("network hiccup"))
    assert row["status"] == "queued" and row["attempts"] == 1


def test_permanent_error_fails_without_retry(temp_db) -> None:  # noqa: ANN001
    """A private/deleted video fails immediately — retrying can't help."""
    row = _run_with(jobs.PermanentError("This video is unavailable"))
    assert row["status"] == "failed" and "unavailable" in row["error"]


def test_rate_limit_pauses_without_using_an_attempt(temp_db) -> None:  # noqa: ANN001
    """YouTube's bot wall pauses the job; the attempt counter is given back."""
    row = _run_with(RateLimitedError("not a bot"))
    assert row["status"] == "queued" and row["attempts"] == 0


def test_crashed_running_job_is_requeued(temp_db) -> None:  # noqa: ANN001
    """A job left 'running' by a crash goes back in the queue when the worker starts."""
    job_id = jobs.enqueue("test_job", {})
    jobs._claim_next_job()  # now "running" — and then the worker "crashes"
    assert jobs.requeue_interrupted() == 1
    with db.session_scope() as s:
        assert s.get(jobs.Job, job_id).status == "queued"


def test_failed_job_sends_one_alert(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """A job that fails for good → one Telegram alert with the readable reason."""
    sent = []
    monkeypatch.setattr(jobs, "_alert", lambda text, key=None: sent.append(text))
    _run_with(jobs.PermanentError("This video is private"))
    assert len(sent) == 1 and "This video is private" in sent[0]
