"""
core/ffmpeg.py — small helpers around the ffmpeg / ffprobe command-line tools.

    probe()          read width, height, duration, fps of a video
    extract_audio()  make a 16 kHz mono WAV (what Whisper wants)
    run_ffmpeg()     run any ffmpeg command and raise a readable error if it fails
    video_encoder_args()  pick NVENC (GPU) if available, otherwise x264 (CPU)
"""

import json
import logging
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from samclips.config import get_settings

log = logging.getLogger(__name__)


class FFmpegError(RuntimeError):
    """ffmpeg/ffprobe returned an error."""


@dataclass(frozen=True)
class VideoInfo:
    """Basic facts about a video file."""

    width: int
    height: int
    duration: float
    fps: float
    has_audio: bool


def run_ffmpeg(args: list[str], cwd: Path | None = None) -> None:
    """
    Run `ffmpeg <args>` and raise FFmpegError with the last lines of output on failure.

    `cwd` lets us use short relative paths inside filters (e.g. subtitles=captions.ass),
    which avoids Windows drive-letter escaping problems in ffmpeg filter syntax.
    """
    # -hide_banner -loglevel error keeps output short; -y overwrites existing files
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    log.debug("ffmpeg %s", " ".join(args))
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        # Only keep the tail of stderr — the useful part of ffmpeg errors is at the end
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-15:])
        raise FFmpegError(f"ffmpeg failed ({proc.returncode}):\n{tail}")


def probe(path: Path, allow_audio_only: bool = False) -> VideoInfo:
    """
    Read video size, length, frame rate and whether there is an audio track.
    `allow_audio_only`: an audio file (audio-first download of a long VOD) → width/height/fps 0.
    """
    # Ask ffprobe for stream + container info as JSON
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise FFmpegError(f"ffprobe failed for {path}: {proc.stderr.strip()[:500]}")
    info = json.loads(proc.stdout)

    # Find the first video and audio streams
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        if allow_audio_only and audio is not None:
            duration = float(info.get("format", {}).get("duration") or audio.get("duration") or 0.0)
            return VideoInfo(width=0, height=0, duration=duration, fps=0.0, has_audio=True)
        raise FFmpegError(f"No video stream in {path}")

    # Frame rate comes as a fraction string like "30000/1001"
    num, _, den = (video.get("avg_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0

    # Duration: prefer the container's value, fall back to the stream's
    duration = float(info.get("format", {}).get("duration") or video.get("duration") or 0.0)

    return VideoInfo(
        width=int(video["width"]),
        height=int(video["height"]),
        duration=duration,
        fps=fps or 30.0,
        has_audio=audio is not None,
    )


def extract_audio(video_path: Path, wav_path: Path) -> Path:
    """Convert the video's audio to 16 kHz mono WAV for Whisper (fast and small)."""
    run_ffmpeg(["-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)])
    return wav_path


@lru_cache
def nvenc_available() -> bool:
    """Check once whether the NVIDIA hardware encoder actually works on this machine."""
    # Encode 0.1s of a test pattern with h264_nvenc into nowhere; success = NVENC works
    try:
        run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1", "-c:v", "h264_nvenc", "-f", "null", "-"])
        return True
    except FFmpegError:
        return False


def video_encoder_args() -> list[str]:
    """
    Encoder arguments for final clips.

    NVENC (GPU) is ~5–10x faster than x264 on a laptop; quality is set with constant-quality mode.
    """
    choice = get_settings().video_encoder
    use_nvenc = choice == "h264_nvenc" or (choice == "auto" and nvenc_available())
    if use_nvenc:
        # p5 = good quality/speed balance, vbr + cq 21 ≈ visually clean for social media
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0"]
    # CPU fallback
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
