"""
tests/test_upkeep.py — less memory + disk (PLAN K): Whisper idle unload, finished videos freed,
old Studio preview copies deleted.
"""

import os
import time
from datetime import UTC, datetime, timedelta

import pytest

from samclips import config, paths
from samclips.core import db
from samclips.core.models import Clip, Moment, Post, Source
from samclips.services import pipeline, upkeep
from samclips.services.transcribe import service as whisper

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_whisper_unloads_only_when_idle(monkeypatch) -> None:  # noqa: ANN001
    """Loaded + idle past the limit → freed; in use or recently used → kept."""
    monkeypatch.setattr(whisper, "_model", object())
    monkeypatch.setattr(whisper, "_last_used", 1000.0)
    monkeypatch.setattr(whisper, "_in_use", 1)
    assert not whisper.unload_if_idle(300, now=2000.0)  # busy
    monkeypatch.setattr(whisper, "_in_use", 0)
    assert not whisper.unload_if_idle(300, now=1100.0)  # used 100 s ago
    assert whisper.unload_if_idle(300, now=2000.0) and whisper._model is None


def _source_with_clip(clip_status: str, post_status: str | None, age_days: float) -> int:
    """A finished video with one clip (+ optional post), its files on disk, last changed `age_days` ago."""
    _source_with_clip.n = getattr(_source_with_clip, "n", 0) + 1
    sid = pipeline.create_source(f"https://youtu.be/{_source_with_clip.n}", 1, {})
    folder = paths.source_dir(sid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "source.mp4").write_bytes(b"x" * 1000)
    (folder / "sections").mkdir()
    (folder / "sections" / "part.mp4").write_bytes(b"x" * 500)
    (folder / "transcript.json").write_text("{}", encoding="utf-8")
    with db.session_scope() as s:
        src = s.get(Source, sid)
        src.status, src.video_path = "done", str(folder / "source.mp4")
        src.updated_at = (NOW - timedelta(days=age_days)).replace(tzinfo=None)
        m = Moment(source_id=sid, start_sec=0, end_sec=30)
        s.add(m)
        s.flush()
        c = Clip(moment_id=m.id, status=clip_status)
        s.add(c)
        s.flush()
        if post_status:
            s.add(Post(clip_id=c.id, account_id=1, platform="tiktok", status=post_status, scheduled_at=NOW))
    with db.session_scope() as s:  # keep the age (onupdate would stamp "now" on the next change)
        s.get(Source, sid).updated_at = (NOW - timedelta(days=age_days)).replace(tzinfo=None)
    return sid


def test_finished_videos_are_freed_transcript_kept(temp, monkeypatch) -> None:  # noqa: ANN001
    """Posted / rejected and old → files gone, transcript kept; waiting or recent → untouched."""
    from samclips.core.models import Account, Channel

    with db.session_scope() as s:
        ch = Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        s.add(Account(channel_id=ch.id, platform="tiktok", handle="@c"))
    done = _source_with_clip("approved", "posted", age_days=5)
    rejected = _source_with_clip("rejected", None, age_days=5)
    waiting = _source_with_clip("approved", "scheduled", age_days=5)
    in_review = _source_with_clip("pending_review", None, age_days=5)
    recent = _source_with_clip("approved", "posted", age_days=1)
    freed = upkeep.free_finished_sources(keep_days=3, now=NOW)
    assert freed == 3000  # (1000 + 500) × 2 videos
    for sid in (done, rejected):
        folder = paths.source_dir(sid)
        assert not (folder / "source.mp4").exists() and not (folder / "sections").exists()
        assert (folder / "transcript.json").exists()
        assert pipeline.load_options(sid)["video_freed"] is True
    for sid in (waiting, in_review, recent):
        assert (paths.source_dir(sid) / "source.mp4").exists()
    assert upkeep.free_finished_sources(keep_days=3, now=NOW) == 0  # nothing twice


def test_render_later_on_a_freed_video_says_why(temp) -> None:  # noqa: ANN001
    """'Render' on a saved moment of a freed video → a permanent, readable error (no retries)."""
    from samclips.core.jobs import PermanentError

    sid = _source_with_clip("rejected", None, age_days=5)
    upkeep.free_finished_sources(keep_days=3, now=NOW)
    with db.session_scope() as s:
        mid = s.query(Moment).filter(Moment.source_id == sid).one().id
    with pytest.raises(PermanentError, match="disk space"):
        pipeline.render_moment_job({"moment_id": mid})


def test_old_studio_preview_copies_are_deleted(temp) -> None:  # noqa: ANN001
    """A project untouched for 20 days loses its proxy; a fresh one keeps it."""
    from samclips.services.studio import store

    old, fresh = store.studio_dir() / "aaaaaaaa", store.studio_dir() / "bbbbbbbb"
    for p in (old, fresh):
        (p / "preview").mkdir(parents=True)
        (p / "preview" / "proxy.mp4").write_bytes(b"x" * 100)
        (p / "project.json").write_text("{}", encoding="utf-8")
    twenty_days = time.time() - 20 * 86400
    os.utime(old / "project.json", (twenty_days, twenty_days))
    assert upkeep.clean_studio_proxies(keep_days=14) == 100
    assert not (old / "preview" / "proxy.mp4").exists() and (fresh / "preview" / "proxy.mp4").exists()
