"""
services/upkeep.py — keep the disk from filling up (PLAN "Scaling safely" K).

    free_finished_sources()   a video whose clips are all finished (posted / rejected / expired /
                              failed) for `source_keep_days` → its video files are deleted; the
                              transcript, moments and options stay (looked up later, learning)
    clean_studio_proxies()    Studio's light preview copies of projects not opened for
                              `studio_proxy_keep_days` (the editor makes a new one on demand)
    run_hourly()              both, called by the worker once an hour

Only files INSIDE SamClips' own folders are touched: a local video you added from your own disk is
never deleted (its source folder only holds SamClips' copies / caches).
"""

import logging
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.models import Clip, Moment, Post, Source

log = logging.getLogger(__name__)

VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".m4a", ".mp3", ".wav", ".opus", ".aac", ".part"}
KEEP_NAMES = {"transcript.json", "options.json", "meta.json", "energy.json", "facecam.json", "gemini.json",
              "motion.json"}  # fmt: skip
WAITING_POSTS = ("scheduled", "posting")


def _still_needed(s, source_id: int) -> bool:  # noqa: ANN001
    """Does any clip of this video still need the video (rendering, in Review, or not posted yet)?"""
    clips = s.execute(
        select(Clip.id, Clip.status).join(Moment, Moment.id == Clip.moment_id).where(Moment.source_id == source_id)
    ).all()
    for clip_id, status in clips:
        if status in ("rendering", "pending_review"):
            return True
        if status == "approved":
            posts = s.scalars(select(Post.status).where(Post.clip_id == clip_id)).all()
            # Approved but never scheduled (no channel yet), or a post still waiting → keep the video
            if not posts or any(p in WAITING_POSTS for p in posts):
                return True
    return False


def _media_files(folder: Path) -> list[Path]:
    """Video / audio files (and the cut-part cache) inside a source folder — never the .json data."""
    if not folder.is_dir():
        return []
    out = []
    for f in folder.rglob("*"):
        if f.is_file() and f.name not in KEEP_NAMES and (f.suffix.lower() in VIDEO_EXT or f.parent.name == "sections"):
            out.append(f)
    return out


def free_finished_sources(keep_days: float | None = None, now: datetime | None = None) -> int:
    """Delete the video files of finished sources older than `keep_days`. Returns bytes freed."""
    from samclips.services.pipeline import load_options, save_options

    keep_days = get_settings().source_keep_days if keep_days is None else keep_days
    if keep_days <= 0:
        return 0
    now = now or datetime.now(UTC)
    cutoff = (now - timedelta(days=keep_days)).replace(tzinfo=None)
    freed = 0
    with session_scope() as s:
        sources = s.scalars(
            select(Source).where(Source.status.in_(("done", "skipped", "failed")), Source.updated_at <= cutoff)
        ).all()
        candidates = [(src.id, src.kind) for src in sources if not _still_needed(s, src.id)]
    for sid, kind in candidates:
        if kind == "studio" or load_options(sid).get("video_freed"):
            continue  # a Studio export lives in its clip folder; already freed
        files = _media_files(paths.source_dir(sid))
        if not files:
            continue
        for f in files:
            try:
                size = f.stat().st_size
                f.unlink()
                freed += size
            except OSError:  # in use / already gone → try again next hour
                log.debug("Couldn't delete %s", f, exc_info=True)
        shutil.rmtree(paths.source_dir(sid) / "sections", ignore_errors=True)
        save_options(sid, {"video_freed": True})
    if freed:
        log.info("Upkeep: freed %.2f GB of finished videos (transcripts kept)", freed / 1e9)
    return freed


def clean_studio_proxies(keep_days: float | None = None) -> int:
    """Delete preview copies of Studio projects not touched for `keep_days`. Returns bytes freed."""
    keep_days = get_settings().studio_proxy_keep_days if keep_days is None else keep_days
    if keep_days <= 0:
        return 0
    from samclips.services.studio import store

    root = store.studio_dir()  # projects are studio/<id>/ (presets, kits, uploads sit beside them)
    if not root.is_dir():
        return 0
    cutoff = time.time() - keep_days * 86400
    freed = 0
    for project in root.iterdir():
        if not project.is_dir():
            continue
        proxy = project / "preview" / "proxy.mp4"
        meta = project / "project.json"
        last = meta.stat().st_mtime if meta.is_file() else project.stat().st_mtime
        if proxy.is_file() and last < cutoff:
            freed += proxy.stat().st_size
            proxy.unlink(missing_ok=True)
    if freed:
        log.info("Upkeep: deleted %.2f GB of old Studio preview copies", freed / 1e9)
    return freed


def run_hourly() -> None:
    """The worker's hourly disk upkeep (each part on its own: one failing never stops the other)."""
    for step in (free_finished_sources, clean_studio_proxies):
        try:
            step()
        except Exception:
            log.exception("Upkeep step %s failed", step.__name__)
