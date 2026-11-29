"""
studio/proxy.py — a light preview copy of a big video, for smooth scrubbing ("instant 4K scrubbing").

Seeking in a 4K or very long video makes the browser stall. A 540p copy with a keyframe every
half second seeks instantly. It is made in the background (GPU encoder when available) and
used only by the editor's player — the export always reads the original file.
"""

import logging
import subprocess
import threading
from pathlib import Path

from samclips.core import ffmpeg
from samclips.services.studio import store
from samclips.services.studio.schemas import Project

log = logging.getLogger(__name__)

_RUNNING: dict[str, dict] = {}  # project id → {"progress": 0–1, "error": str}
_LOCK = threading.Lock()


def proxy_path(project: Project) -> Path:
    """Where the project's preview copy lives."""
    return store.project_dir(project.id) / "preview" / "proxy.mp4"


def suggested(project: Project) -> bool:
    """Worth making: bigger than 1080p, or longer than 30 minutes."""
    return project.source.height > 1080 or project.source.duration > 1800


def status(project: Project) -> dict:
    """{"state": none | making | ready | error, "progress": 0–1, "suggested": bool}."""
    if project.id in _RUNNING:
        run = _RUNNING[project.id]
        return {"state": "error" if run.get("error") else "making", "progress": run["progress"],
                "error": run.get("error", ""), "suggested": suggested(project)}  # fmt: skip
    if proxy_path(project).is_file():
        return {"state": "ready", "progress": 1.0, "suggested": suggested(project)}
    return {"state": "none", "progress": 0.0, "suggested": suggested(project)}


def start(project: Project) -> dict:
    """Start making the preview copy (no-op when it exists or is being made)."""
    with _LOCK:
        # A failed attempt may be tried again
        if _RUNNING.get(project.id, {}).get("error"):
            _RUNNING.pop(project.id)
        if project.id in _RUNNING or proxy_path(project).is_file():
            return status(project)
        _RUNNING[project.id] = {"progress": 0.0}
    threading.Thread(target=_make, args=(project,), daemon=True, name=f"studio-proxy-{project.id}").start()
    return status(project)


def _make(project: Project) -> None:
    """Thread body: encode the 540p copy, reading ffmpeg's progress."""
    out = proxy_path(project)
    tmp = out.with_name("proxy.part.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    enc = (
        ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", "30"]
        if ffmpeg.nvenc_available()
        else ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"]
    )
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", project.source.path,
        "-vf", "scale=-2:540", *enc, "-g", "15", "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp),
    ]  # fmt: skip
    run = _RUNNING[project.id]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace"
        )
        for line in proc.stdout:
            if line.startswith("out_time_us=") and project.source.duration:
                try:
                    run["progress"] = min(0.99, int(line.split("=", 1)[1]) / 1e6 / project.source.duration)
                except ValueError:
                    pass
        if proc.wait() != 0:
            raise RuntimeError((proc.stderr.read() or "ffmpeg failed")[-500:])
        tmp.replace(out)
        _RUNNING.pop(project.id, None)
    except Exception as exc:  # noqa: BLE001 - shown in the editor
        log.warning("Preview copy failed for %s: %s", project.id, exc)
        run["error"] = str(exc)
        tmp.unlink(missing_ok=True)
