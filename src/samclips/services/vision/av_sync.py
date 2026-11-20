"""
vision/av_sync.py — measure and repair audio/video offset in a recording (lip-sync check).

Why: YouTube live sends video and audio as SEPARATE streams. The old recorder let ffmpeg reset each
to 0 on its own, so a recording could have its audio up to ~2 s ahead of the picture (measured
2026-11-20: the two streams' first pieces started 2.0 s / 0.01 s apart on YouTube's clock — it
varies per recording). Fixed in live/recorder.py (-copyts); this repairs recordings made before.

How the offset is measured (needs a visible face, e.g. the facecam):
    mouth-area motion per frame  ×  voice loudness (game sound removed by Demucs)
    → cross-correlate over ±3 s → the shift with the best match = the offset
    offset > 0  ⇒  the picture is LATE (audio comes first) by that many seconds
"""

import logging
import subprocess
from pathlib import Path

import numpy as np

from samclips.core import ffmpeg

log = logging.getLogger(__name__)

FPS = 25  # analysis rate (40 ms steps)
MAX_LAG_SEC = 3.0


def measure_offset(
    video: Path, box: tuple[int, int, int, int], start: float = 0.0, seconds: float = 90.0
) -> tuple[float, float]:
    """
    (offset_sec, confidence) for [start, start+seconds] of `video`, using the face box (x, y, w, h).
    confidence = correlation peak height relative to the others (≥ 2 is a clear match).
    """
    from samclips.services.transcribe import align

    motion = _mouth_motion(video, box, start, seconds)
    voice = align._load_audio(video, start, start + seconds, isolate_voice=True)
    hop = int(16_000 / FPS)
    n = min(len(motion), len(voice) // hop)
    energy = np.sqrt(np.mean(voice[: n * hop].reshape(n, hop) ** 2, axis=1))
    # Talking = voice getting louder/softer → compare CHANGES in loudness with mouth movement
    loud = np.abs(np.diff(np.log(energy + 1e-4), prepend=np.log(energy[0] + 1e-4)))
    m, a = _z(motion[:n]), _z(loud[:n])
    lags = range(-int(MAX_LAG_SEC * FPS), int(MAX_LAG_SEC * FPS) + 1)
    scores = np.array([_corr(m, a, lag) for lag in lags])
    best = int(np.argmax(scores))
    others = np.delete(scores, range(max(0, best - 3), best + 4))
    confidence = float((scores[best] - others.mean()) / (others.std() + 1e-9))
    return round(list(lags)[best] / FPS, 2), round(confidence, 1)


def shift_picture(video: Path, out: Path, offset: float) -> Path:
    """Write a copy whose picture plays `offset` seconds EARLIER (audio untouched, so transcripts stay valid)."""
    args = ["-y", "-ss", f"{offset:.3f}", "-i", str(video), "-i", str(video), "-map", "0:v:0", "-map", "1:a:0"]
    ffmpeg.run_ffmpeg([*args, *ffmpeg.video_encoder_args(), "-c:a", "copy", "-movflags", "+faststart", str(out)])
    return out


# ---------------------------------------------------------------- helpers


def _mouth_motion(video: Path, box: tuple[int, int, int, int], start: float, seconds: float) -> np.ndarray:
    """Mean frame-to-frame change of the lower half of the face box (where the mouth is)."""
    x, y, w, h = box
    my, mh = y + h // 2, h // 2  # lower half
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(video),
        "-vf", f"crop={w}:{mh}:{x}:{my},scale=64:32,format=gray,fps={FPS}", "-f", "rawvideo", "-",
    ]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 32, 64).astype(np.float32)
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    return np.concatenate([[diff[0] if len(diff) else 0.0], diff])


def _z(x: np.ndarray) -> np.ndarray:
    return (x - x.mean()) / (x.std() + 1e-9)


def _corr(motion: np.ndarray, audio: np.ndarray, lag: int) -> float:
    """Correlation when the motion series is moved `lag` frames later than the audio."""
    if lag >= 0:
        a, m = audio[: len(audio) - lag], motion[lag:]
    else:
        a, m = audio[-lag:], motion[: len(motion) + lag]
    return float(np.dot(a, m) / max(1, len(a)))
