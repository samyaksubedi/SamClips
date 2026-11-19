"""
vision/frames.py — read video frames quickly as numpy arrays.

ffmpeg decodes + downscales the video and streams raw pixels to us through a pipe.
That's much faster than reading full-size frames with OpenCV and resizing them in Python.
"""

import subprocess
from pathlib import Path

import numpy as np

from samclips.core.ffmpeg import VideoInfo


def _out_size(info: VideoInfo, width: int) -> tuple[int, int]:
    """Output (width, height) keeping the aspect ratio, both even numbers."""
    width = min(width, info.width) - min(width, info.width) % 2
    height = round(width * info.height / info.width / 2) * 2
    return width, height


def read_frames(
    video: Path, info: VideoInfo, start: float, duration: float, fps: float = 3.0, width: int = 512
) -> list[tuple[float, np.ndarray]]:
    """
    Return [(time_in_source_seconds, frame_BGR), ...] sampled `fps` times per second
    between `start` and `start + duration`, downscaled to `width` pixels wide.
    """
    w, h = _out_size(info, width)
    # -ss before -i = fast seek; fps filter picks frames evenly; rawvideo bgr24 = OpenCV's pixel format
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(video),
        "-vf",
        f"fps={fps},scale={w}:{h}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout

    # Split the byte stream into individual frames
    frame_bytes = w * h * 3
    count = len(raw) // frame_bytes
    frames = np.frombuffer(raw[: count * frame_bytes], dtype=np.uint8).reshape(count, h, w, 3)

    # Frame i was taken at roughly start + i / fps
    return [(start + i / fps, frames[i]) for i in range(count)]


def grab_frame(video: Path, info: VideoInfo, t: float, width: int = 640) -> np.ndarray | None:
    """Return one downscaled frame at time `t` (or None if it couldn't be read)."""
    w, h = _out_size(info, width)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{t:.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-vf",
        f"scale={w}:{h}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
    if len(raw) < w * h * 3:
        return None
    return np.frombuffer(raw[: w * h * 3], dtype=np.uint8).reshape(h, w, 3)


def save_full_frame(video: Path, t: float, out_path: Path) -> Path:
    """Save a full-resolution JPG of the frame at `t` (used when Claude needs to look at a frame)."""
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{t:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(out_path),
        ],
        capture_output=True,
        check=False,
    )
    return out_path
