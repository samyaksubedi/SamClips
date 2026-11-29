"""
ingest/service.py — get a source video onto the disk.

Supported inputs (what campaign briefs usually link):
    * local file path            → copied into the source folder
    * Google Drive file link     → gdown
    * direct .mp4/.mov/... link  → plain HTTP download (httpx)
    * anything else (YouTube, Twitch/Kick VODs, TikTok, X, ...) → yt-dlp
"""

import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from samclips import paths
from samclips.config import get_settings
from samclips.core.ytdlp import RateLimitedError, is_bot_block

log = logging.getLogger(__name__)

# File endings that mean "this URL is the video file itself"
_DIRECT_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")


@dataclass
class IngestResult:
    """What the download produced."""

    kind: str  # local | drive | direct | ytdlp
    video_path: Path
    title: str | None


_DRIVE_FOLDER = re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([\w-]{10,})")
_VIDEO_NAME = re.compile(r"\.(mp4|mov|mkv|webm|m4v|avi)$", re.IGNORECASE)


def is_drive_folder(url: str) -> bool:
    """A shared Google Drive FOLDER link (many videos), not a single file."""
    return bool(_DRIVE_FOLDER.search(url or ""))


def drive_folder_videos(url: str) -> list[str]:
    """
    The video files of a shared Drive folder as single-file links (…/file/d/<id>/view), in the
    folder's order. Lists only — nothing is downloaded (each file becomes its own video later).
    """
    import gdown

    files = gdown.download_folder(url=url, skip_download=True, quiet=True, use_cookies=False) or []
    out = []
    for f in files:
        name = getattr(f, "path", "") or getattr(f, "local_path", "")
        if _VIDEO_NAME.search(str(name)) and getattr(f, "id", None):
            out.append(f"https://drive.google.com/file/d/{f.id}/view")
    return out


def expand(url: str) -> list[str]:
    """
    A link that stands for SEVERAL videos → one link per video (a Drive folder); anything else →
    itself. Used before queueing so every video of a folder becomes its own source.
    """
    if is_drive_folder(url):
        found = drive_folder_videos(url)
        if not found:
            raise ValueError("No videos found in that Drive folder (is it shared with 'Anyone with the link'?)")
        return found
    return [url]


def detect_kind(url: str) -> str:
    """Decide which downloader to use for a link or path."""
    # A path that exists on this PC
    if Path(url).expanduser().exists():
        return "local"
    host = urlparse(url).netloc.lower()
    # Google Drive share links
    if "drive.google.com" in host or "docs.google.com" in host:
        return "drive"
    # URLs that end in a video file extension
    if urlparse(url).path.lower().endswith(_DIRECT_EXTENSIONS):
        return "direct"
    # Everything else: yt-dlp supports 1000+ sites
    return "ytdlp"


# Download errors that retrying can never fix (→ job fails at once instead of 3 retries)
_PERMANENT_HINTS = (
    "private video", "video unavailable", "is unavailable", "has been removed", "unsupported url", "not a valid url",
    "http error 404", "http error 410", "confirm your age", "members-only", "this video is not available",
    "account associated with this video has been terminated", "does not exist",
)  # fmt: skip


def download(url: str, source_id: int) -> IngestResult:
    """Download/copy `url` into C:\\SamClipsData\\sources\\<source_id>\\ and return the file path."""
    from samclips.core.jobs import PermanentError

    out_dir = paths.source_dir(source_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    # A local path (C:\..., D:/..., /..., ~...) that doesn't exist is a typo, not a link to download
    if re.match(r"^([A-Za-z]:[\\/]|[\\/]|~)", url) and not Path(url).expanduser().exists():
        raise PermanentError(f"File not found: {url}")
    kind = detect_kind(url)
    log.info("Ingest #%d via %s: %s", source_id, kind, url)

    # Dispatch to the right downloader; classify errors that will never succeed as permanent
    try:
        if kind == "local":
            return _copy_local(Path(url).expanduser(), out_dir)
        if kind == "drive":
            return _download_drive(url, out_dir)
        if kind == "direct":
            return _download_direct(url, out_dir)
        return _download_ytdlp(url, out_dir)
    except PermanentError:
        raise
    except Exception as exc:
        # YouTube's bot wall → pause + retry later (a low-quality fallback would ruin the clips)
        if is_bot_block(exc):
            raise RateLimitedError(
                "YouTube is rate-limiting this PC — will retry in ~30 min. Permanent fix: set "
                "SAMCLIPS_YTDLP_COOKIES_BROWSER to a logged-in browser profile (see .env.example)."
            ) from exc
        if any(hint in str(exc).lower() for hint in _PERMANENT_HINTS):
            raise PermanentError(f"Can't download {url}: {exc}") from exc
        raise


def _copy_local(path: Path, out_dir: Path) -> IngestResult:
    """
    Copy a file that's already on disk (keeps the original untouched) — except live spike cuts
    made by SamClips itself (inside the recordings folder): those are MOVED, so each ~100 MB
    cut isn't stored twice.
    """
    target = out_dir / f"source{path.suffix.lower()}"
    try:
        ours = path.resolve().is_relative_to(paths.recordings_dir().resolve())
    except OSError:
        ours = False
    if ours:
        shutil.move(str(path), target)
    else:
        shutil.copy2(path, target)
    return IngestResult("local", target, path.stem)


def _download_drive(url: str, out_dir: Path) -> IngestResult:
    """Download a single Google Drive file (folders come in a later phase)."""
    import gdown

    target = out_dir / "source.mp4"
    # fuzzy=True lets gdown understand normal "share" links, not only direct ids
    result = gdown.download(url, str(target), quiet=True, fuzzy=True)
    if not result:
        raise RuntimeError("Google Drive download failed (is the file shared publicly?)")
    return IngestResult("drive", target, None)


def _download_direct(url: str, out_dir: Path) -> IngestResult:
    """Stream a direct video URL to disk in chunks (works for multi-GB files)."""
    suffix = Path(urlparse(url).path).suffix.lower() or ".mp4"
    target = out_dir / f"source{suffix}"
    # follow_redirects: many CDNs redirect to the real file
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as resp:
        resp.raise_for_status()
        with target.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                fh.write(chunk)
    return IngestResult("direct", target, Path(urlparse(url).path).stem)


def download_height(url: str, duration_sec: float | None = None) -> int:
    """
    Max video height to download. Normally `download_max_height` (1440p keeps small facecams
    sharp), but LONG YouTube VODs are capped at `long_vod_max_height` (1080p): YouTube can't do
    part downloads, so a 10-hour stream comes in full — 1440p would be ~2× the disk and time.
    """
    settings = get_settings()
    max_h = settings.download_max_height
    cap_min = settings.long_vod_minutes
    if cap_min <= 0 or settings.long_vod_max_height >= max_h:
        return max_h  # cap switched off / not lower than the normal limit
    if "youtube.com/" not in url and "youtu.be/" not in url:
        return max_h  # only YouTube downloads whole VODs (Twitch long VODs go audio-first)
    if duration_sec is None:
        duration_sec = remote_duration(url)  # one small yt-dlp request
    if duration_sec and duration_sec >= cap_min * 60:
        log.info("Long VOD (%.0f min) → downloading at most %dp", duration_sec / 60, settings.long_vod_max_height)
        return settings.long_vod_max_height
    return max_h


def _download_ytdlp(url: str, out_dir: Path) -> IngestResult:
    """Download with yt-dlp (max height from settings, default 1440p), merged into one MP4."""
    from yt_dlp import YoutubeDL

    max_h = download_height(url)
    options = {
        # Best video ≤ max height + best audio, fall back to the best single file ≤ max height
        "format": f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "noplaylist": True,  # a playlist link downloads only the linked video (playlists: later phase)
        "quiet": True,
        "no_warnings": True,
        # YouTube now needs a JavaScript runtime; Node is installed on this PC
        "js_runtimes": {"node": {}, "deno": {}},
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)

    # yt-dlp tells us the final file name after merging
    target = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not target.exists():
        # Fallback: find whatever "source.*" file was produced
        candidates = sorted(out_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
        if not candidates:
            raise RuntimeError("yt-dlp finished but no file was found")
        target = candidates[0]
    title = re.sub(r"\s+", " ", info.get("title") or "").strip() or None

    # Remember which channel this came from (used to reuse that streamer's facecam layout)
    channel_id = info.get("channel_id") or info.get("uploader_id")
    site = (info.get("extractor_key") or "web").lower()
    write_meta(
        out_dir,
        {
            "channel_key": f"{site}:{channel_id}" if channel_id else None,
            "channel_name": info.get("channel") or info.get("uploader"),
            # The uploader's channel page (used to link the video to its creator + their picture)
            "channel_url": info.get("channel_url") or info.get("uploader_url"),
            "webpage_url": info.get("webpage_url"),
        },
    )
    return IngestResult("ytdlp", target, title)


def write_meta(out_dir: Path, meta: dict) -> None:
    """Save extra facts about a source (channel, page url) as meta.json next to the video."""
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def read_meta(source_id: int) -> dict:
    """Read meta.json for a source ({} if it doesn't exist)."""
    path = paths.source_dir(source_id) / "meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# ---------------------------------------------------------------- audio-first (long VODs)


def remote_duration(url: str) -> float | None:
    """Length of an online video in seconds without downloading it (one yt-dlp request; None = unknown)."""
    from yt_dlp import YoutubeDL

    try:
        with YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
                        "js_runtimes": {"node": {}, "deno": {}}}) as ydl:  # fmt: skip
            info = ydl.extract_info(url, download=False, process=False)
        return float(info.get("duration") or 0) or None
    except Exception as exc:  # unknown → the caller just downloads normally
        log.info("Could not read the length of %s: %s", url, exc)
        return None


def download_audio(url: str, source_id: int) -> IngestResult:
    """
    Audio only (≈ 30× smaller than the video): a 12-hour stream is ~700 MB instead of 20–30 GB.
    The moment finding only needs the sound; the clipped parts are downloaded later as video.
    """
    from yt_dlp import YoutubeDL

    out_dir = paths.source_dir(source_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    options = {
        "format": "bestaudio/best",
        "outtmpl": str(out_dir / "audio.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "js_runtimes": {"node": {}, "deno": {}},
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    target = Path(ydl.prepare_filename(info))
    if not target.exists():
        found = sorted(out_dir.glob("audio.*"), key=lambda p: p.stat().st_size, reverse=True)
        if not found:
            raise RuntimeError("yt-dlp finished but no audio file was found")
        target = found[0]
    channel_id = info.get("channel_id") or info.get("uploader_id")
    site = (info.get("extractor_key") or "web").lower()
    write_meta(out_dir, {"channel_key": f"{site}:{channel_id}" if channel_id else None,
                         "channel_name": info.get("channel") or info.get("uploader"),
                         "channel_url": info.get("channel_url") or info.get("uploader_url"),
                         "webpage_url": info.get("webpage_url") or url})  # fmt: skip
    title = re.sub(r"\s+", " ", info.get("title") or "").strip() or None
    return IngestResult(video_path=target, title=title, kind="ytdlp")


def download_section(url: str, source_id: int, start: float, end: float) -> Path:
    """
    Download only [start, end] of an online video, cut exactly at `start` (so times line up).

    yt-dlp only looks up the direct video + audio stream links (one request); our own ffmpeg then
    seeks into both and re-encodes just this part (yt-dlp's own section download stalled/died:
    "ffmpeg exited with code 143"). Cached per range in sources/<id>/sections/.
    """
    from yt_dlp import YoutubeDL

    from samclips.core import ffmpeg

    folder = paths.source_dir(source_id) / "sections"
    folder.mkdir(parents=True, exist_ok=True)
    done = folder / f"{int(start * 10):08d}_{int(end * 10):08d}.mp4"
    if done.exists() and done.stat().st_size > 0:
        return done
    max_h = get_settings().download_max_height
    with YoutubeDL({"format": f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b", "quiet": True, "no_warnings": True,
                    "noplaylist": True, "js_runtimes": {"node": {}, "deno": {}}}) as ydl:  # fmt: skip
        info = ydl.extract_info(url, download=False)
    formats = info.get("requested_formats") or [info]
    links = [f["url"] for f in formats]
    inputs: list[str] = []
    for f in formats:
        # The same request headers yt-dlp uses for this stream (YouTube answers 403 without them)
        hdrs = f.get("http_headers") or info.get("http_headers") or {}
        headers = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
        # -ss before -i on each input = fast seek; re-encoding makes the cut frame-exact
        inputs += ["-headers", headers, "-reconnect", "1", "-reconnect_delay_max", "10",
                   "-ss", f"{start:.3f}", "-i", f["url"]]  # fmt: skip
    maps = ["-map", "0:v:0", "-map", "1:a:0"] if len(links) == 2 else ["-map", "0:v:0", "-map", "0:a:0?"]
    tmp = done.with_suffix(".part.mp4")
    ffmpeg.run_ffmpeg(
        [
            "-y",
            *inputs,
            *maps,
            "-t",
            f"{end - start:.3f}",
            *ffmpeg.video_encoder_args(),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(tmp),
        ]  # fmt: skip
    )
    tmp.replace(done)
    return done
