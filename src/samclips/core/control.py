"""
core/control.py — pause / resume everything + "is the worker alive?" (Telegram /pause /resume /status).

    pause("telegram")    the worker stops taking jobs, nothing new gets posted or scanned, and the
                         live watcher starts no NEW recordings (running ones finish normally)
    resume()             back to normal
    is_paused()          checked by the worker loop and the live watcher
    beat("worker")       the worker writes this about every minute …
    alive("worker")      … so /status can tell if it's running (heartbeat < 3 minutes old)

Both live as small files in the data folder, so the API, the worker and the live watcher
(separate processes) all see the same state.
"""

import json
import time
from datetime import UTC, datetime

from samclips import paths

ALIVE_SEC = 180  # a heartbeat older than this = the process isn't running


def _pause_file():  # noqa: ANN202 - Path
    return paths.data_dir() / "paused.json"


def pause(by: str = "user") -> None:
    """Pause the automation (see module docstring)."""
    _pause_file().write_text(json.dumps({"by": by, "at": datetime.now(UTC).isoformat()}), encoding="utf-8")


def resume() -> None:
    """Undo pause()."""
    _pause_file().unlink(missing_ok=True)


def is_paused() -> bool:
    """True while paused."""
    return _pause_file().exists()


def paused_info() -> dict | None:
    """{"by", "at"} while paused, else None."""
    try:
        return json.loads(_pause_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"by": "?", "at": None} if is_paused() else None


def _beat_file(name: str):  # noqa: ANN202 - Path
    return paths.data_dir() / f"heartbeat_{name}"


def beat(name: str) -> None:
    """Record 'process `name` is alive now'."""
    _beat_file(name).write_text(str(time.time()), encoding="utf-8")


def last_beat(name: str) -> float | None:
    """Unix time of the last heartbeat (None = never)."""
    try:
        return float(_beat_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def alive(name: str) -> bool:
    """True when `name` sent a heartbeat in the last ALIVE_SEC seconds."""
    t = last_beat(name)
    return t is not None and time.time() - t < ALIVE_SEC
