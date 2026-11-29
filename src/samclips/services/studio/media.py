"""
studio/media.py — helpers the editor needs around files.

    filmstrip()        one picture with N small frames side by side (the timeline's thumbnails)
    library()          SamClips videos that are still on disk (to open them in Studio)
    from_clip()        the video + moment (+ hook) behind a Review clip ("Edit in Studio")
    show_in_folder()   open Windows Explorer with a file selected
"""

import subprocess
import sys
from pathlib import Path

from samclips.core import ffmpeg
from samclips.core.db import session_scope
from samclips.core.models import Clip, Source


def filmstrip(video: Path, duration: float, out: Path, count: int = 24, height: int = 90) -> Path:
    """
    Make (once) a strip of `count` thumbnails across the whole video. Fast: ffmpeg seeks to each
    point with -ss before -i (keyframe seek) instead of decoding the whole video.
    """
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = []
    for i in range(count):
        t = duration * (i + 0.5) / count
        f = out.with_name(f"_f{i:02d}.jpg")
        ffmpeg.run_ffmpeg(
            ["-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf", f"scale=-2:{height}", "-q:v", "5", str(f)]
        )
        frames.append(f)
    # Glue the frames side by side with ffmpeg's tile filter (all frames have the same size)
    ffmpeg.run_ffmpeg(
        ["-i", str(out.with_name("_f%02d.jpg")), "-vf", f"tile={count}x1", "-frames:v", "1", "-q:v", "4", str(out)]
    )
    for f in frames:
        f.unlink(missing_ok=True)
    return out


def library() -> list[dict]:
    """SamClips sources whose video file is still on disk, newest first."""
    out = []
    with session_scope() as s:
        for src in s.query(Source).order_by(Source.id.desc()).limit(200):
            if src.video_path and Path(src.video_path).is_file() and Path(src.video_path).suffix.lower() != ".m4a":
                out.append({"id": src.id, "title": src.title or Path(src.video_path).name, "duration": src.duration_sec,
                            "creator": src.creator_slug})  # fmt: skip
    return out


def source_video(source_id: int) -> Path:
    """The video file of a SamClips source (FileNotFoundError when it's gone)."""
    with session_scope() as s:
        src = s.get(Source, source_id)
        path = Path(src.video_path) if src and src.video_path else None
    if path is None or not path.is_file():
        raise FileNotFoundError(f"Video #{source_id} is no longer on disk")
    return path


def from_clip(clip_id: int) -> dict:
    """Everything needed to open a Review clip in Studio: video, source id, moment times, hook."""
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            raise FileNotFoundError(f"Clip #{clip_id} not found")
        m = clip.moment
        info = {
            "source_id": m.source_id,
            "start": m.start_sec,
            "end": m.end_sec,
            "hook": m.hook,
            "name": m.title or f"Clip {clip_id}",
        }
    info["video"] = source_video(info["source_id"])
    return info


def show_in_folder(path: Path) -> None:
    """Open the file's folder in Explorer with the file selected (Windows; other systems: the folder)."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603, S607 - fixed program, our own path
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])  # noqa: S603, S607
