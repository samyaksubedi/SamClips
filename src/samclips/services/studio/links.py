"""
studio/links.py — "paste a link" for Studio: download the video to this PC, then open it as a project.

    start(url)        begin downloading in a background thread → a download id
    status(id)        progress (0–1), message, and the new project's id when it's ready

Works with every link SamClips' own downloader understands: YouTube / Twitch / Kick / X / TikTok /
Instagram (yt-dlp), Google Drive files and direct .mp4 links. Same quality rules as the automatic
clipper (up to 1440p; long YouTube VODs 1080p). When YouTube rate-limits this PC we stop and say
so — nothing tries to get around the block (see core/ytdlp.py).

Files go to <data>/studio/downloads/<id>/ and are deleted together with their project.
"""

import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from samclips.core.ytdlp import is_bot_block
from samclips.services.ingest import service as ingest
from samclips.services.studio import store

log = logging.getLogger(__name__)


@dataclass
class Download:
    """State of one link download (read by the New project dialog)."""

    id: str
    url: str
    status: str = "starting"  # starting | downloading | opening | done | failed
    progress: float = 0.0
    message: str = "Starting…"
    project_id: str = ""
    error: str = ""
    options: dict = field(default_factory=dict)  # name / import settings for the new project

    def public(self) -> dict:
        """What the API returns."""
        return {k: v for k, v in self.__dict__.items() if k != "options"}


_DOWNLOADS: dict[str, Download] = {}


def downloads_dir() -> Path:
    """Where downloaded videos for Studio are kept."""
    return store.studio_dir() / "downloads"


def start(url: str, name: str = "", import_from: str | None = None, import_group: str = "everything") -> Download:
    """Start downloading `url` in the background; poll `status()` with the returned id."""
    url = url.strip()
    if not re.match(r"^https?://", url):
        raise ValueError("Paste a full link that starts with http:// or https://")
    dl = Download(
        id=uuid.uuid4().hex[:12],
        url=url,
        options={"name": name, "import_from": import_from, "import_group": import_group},
    )
    _DOWNLOADS[dl.id] = dl
    threading.Thread(target=_run, args=(dl,), daemon=True, name=f"studio-link-{dl.id}").start()
    return dl


def status(download_id: str) -> dict | None:
    """Latest state of a download (None = unknown id)."""
    dl = _DOWNLOADS.get(download_id)
    return dl.public() if dl else None


def _run(dl: Download) -> None:
    """Thread body: download, then create the project (errors end up in the download's state)."""
    out_dir = downloads_dir() / dl.id
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        dl.status, dl.message = "downloading", "Downloading…"
        kind = ingest.detect_kind(dl.url)
        if kind == "drive":
            result = ingest._download_drive(dl.url, out_dir)
        elif kind == "direct":
            result = ingest._download_direct(dl.url, out_dir)
        else:
            result = _ytdlp(dl, out_dir)
        dl.status, dl.progress, dl.message = "opening", 1.0, "Opening in Studio…"
        name = dl.options.get("name") or result.title or "Downloaded video"
        project = store.create(result.video_path, name)
        # Optional: copy the look from the last project (same choice as the other ways in)
        if dl.options.get("import_from"):
            project = store.import_after_create(
                project, dl.options["import_from"], dl.options.get("import_group") or "everything"
            )
        dl.project_id = project.id
        dl.status, dl.message = "done", "Ready"
    except Exception as exc:  # noqa: BLE001 - shown in the dialog
        dl.status = "failed"
        if is_bot_block(exc):
            dl.error = "YouTube is rate-limiting this PC right now — try again in about 30 minutes."
        else:
            dl.error = str(exc).splitlines()[-1][:300] if str(exc) else "Download failed"
        dl.message = "Download failed"
        log.warning("Studio link download failed (%s): %s", dl.url, exc)
        # Nothing usable was made → don't leave half-downloaded files behind
        for f in out_dir.glob("*"):
            f.unlink(missing_ok=True)
        out_dir.rmdir()


def _ytdlp(dl: Download, out_dir: Path) -> ingest.IngestResult:
    """yt-dlp download with the clipper's quality rules, reporting progress to `dl`."""
    from yt_dlp import YoutubeDL

    max_h = ingest.download_height(dl.url)

    def hook(d: dict) -> None:
        """yt-dlp progress callback → our progress bar (video and audio come as two parts)."""
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                dl.progress = min(0.99, d.get("downloaded_bytes", 0) / total)
                speed = d.get("speed") or 0
                dl.message = f"Downloading… {int(dl.progress * 100)}%" + (f" · {speed / 1e6:.1f} MB/s" if speed else "")

    options = {
        "format": f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "video.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "js_runtimes": {"node": {}, "deno": {}},
        "noprogress": True,  # progress goes to our own hook (the dialog), not the console
        "progress_hooks": [hook],
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(dl.url, download=True)
    target = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not target.exists():
        candidates = sorted(out_dir.glob("video.*"), key=lambda p: p.stat().st_size, reverse=True)
        if not candidates:
            raise RuntimeError("yt-dlp finished but no file was found")
        target = candidates[0]
    title = re.sub(r"\s+", " ", info.get("title") or "").strip() or None
    return ingest.IngestResult("ytdlp", target, title)
