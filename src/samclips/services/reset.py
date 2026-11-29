"""
services/reset.py — start over: delete all clipping data, keep what's needed to keep working.

    samclips reset          shows what would be deleted (nothing is touched)
    samclips reset --yes    really does it (SamClips must be closed: tray → Quit, worker stopped)

DELETED (database rows + their files):
    source videos, transcripts, moments, clips, posts + stats, campaign submissions, payouts,
    jobs, campaigns (+ their pictures), creators (+ avatars, Viral Indexer data, learned
    playbooks / creator templates), live sessions + recordings, facecam layouts, Claude call log,
    Studio projects + downloads, temp files, old logs, scout / summary / limit state files.
KEPT:
    the code (posting scripts and all), .env settings, the channel + its connected accounts,
    bot-browser logins (browser/), the YouTube token (youtube/), fonts / emoji / sounds /
    AI models (assets/, models/), the live watchlist, the desktop window's storage, Telegram offset.
The database is copied to db/backups/ first.
"""

import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from samclips import paths

log = logging.getLogger(__name__)

# Tables emptied completely (order: children before parents)
TABLES = [
    "post_stats", "submissions", "payouts", "posts", "clips", "moments", "sources", "jobs",
    "live_sessions", "campaigns", "creators", "layout_profiles", "claude_calls",
]  # fmt: skip

# Folders under the data folder whose contents are deleted (the folder itself stays)
FOLDERS = [
    "sources",
    "clips",
    "tmp",
    "studio",
    "recordings",
    "campaign_images",
    "avatars",
    "index",
    "playbooks",
    "templates",
    "logs",
]

# Small state files that belong to the old data
STATE_FILES = ["campaign_watch.json", "scout_state.json", "daily_summary.json", "claude_limit.json"]


def _size(path: Path) -> int:
    """Bytes in a file or folder."""
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def plan() -> dict:
    """What a reset would delete: row counts per table and bytes per folder."""
    con = sqlite3.connect(paths.db_path())
    try:
        existing = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        rows = {t: con.execute(f'select count(*) from "{t}"').fetchone()[0] for t in TABLES if t in existing}
    finally:
        con.close()
    root = paths.data_dir()
    folders = {f: _size(root / f) for f in FOLDERS if (root / f).exists()}
    files = {f: _size(root / f) for f in STATE_FILES if (root / f).exists()}
    return {"rows": rows, "folders": folders, "files": files}


def _worker_process() -> bool:
    """Is any `samclips worker` process (supervisor or lane) running on this PC?"""
    import psutil

    for proc in psutil.process_iter(["cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
        except (psutil.Error, TypeError):
            continue
        if "samclips" in cmd and " worker" in cmd:
            return True
    return False


def running() -> list[str]:
    """Parts of SamClips that are still running (a reset must wait until they're closed)."""
    from samclips.core import control

    out = []
    # A fresh heartbeat alone isn't proof: it stays "fresh" for 3 min after the worker stopped →
    # also look for a real worker process (supervisor or lane)
    if control.alive("worker") and _worker_process():
        out.append("worker")
    try:
        import httpx

        from samclips.config import get_settings

        s = get_settings()
        if httpx.get(f"http://{s.api_host}:{s.api_port}/api/overview", timeout=1.5).status_code == 200:
            out.append("app / API")
    except Exception:  # noqa: BLE001 - not answering = not running
        pass
    return out


def reset() -> dict:
    """Back up the database, then delete everything listed in TABLES / FOLDERS / STATE_FILES."""
    busy = running()
    if busy:
        raise RuntimeError(f"Close SamClips first (still running: {', '.join(busy)}) - tray icon -> Quit")
    before = plan()
    db = paths.db_path()
    # --- 1. Backup of the database (small; lets us look things up later) ---
    backup = db.parent / "backups" / f"samclips-before-reset-{datetime.now():%Y%m%d-%H%M%S}.db"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db, backup)
    # --- 2. Empty the tables; the connected accounts start with a clean slate ---
    con = sqlite3.connect(db)
    try:
        for t in before["rows"]:
            con.execute(f'delete from "{t}"')
        con.execute("update accounts set blocked_until = NULL")
        con.commit()
        con.execute("vacuum")  # give the freed space back to the disk
    finally:
        con.close()
    # --- 3. Files ---
    root = paths.data_dir()
    for f in FOLDERS:
        folder = root / f
        if not folder.is_dir():
            continue
        for child in folder.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                # A file still open (e.g. this very command's own samclips.log) can't be deleted on
                # Windows — skip it instead of aborting the reset halfway through
                try:
                    child.unlink(missing_ok=True)
                except PermissionError:
                    log.warning("Reset: skipped %s (in use)", child)
    for f in STATE_FILES:
        (root / f).unlink(missing_ok=True)
    paths.ensure_dirs()
    freed = sum(before["folders"].values()) + sum(before["files"].values())
    log.info("Reset done: %s rows deleted, %.1f GB freed, backup %s", sum(before["rows"].values()), freed / 1e9, backup)
    return {"backup": str(backup), "rows": before["rows"], "freed_gb": round(freed / 1e9, 2)}
