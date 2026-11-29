"""
vision/motion.py — give Claude "eyes" for movement (PLAN "Scaling safely" H).

Like audio/energy.py does for sound: Claude reads text, so a jump, a fall or someone throwing their
hands up is invisible to it. This measures how much the picture changes every half second and
writes short tags into the transcript Claude reads.

    measure(video)        2 small grey frames a second (160 px wide), streamed from ffmpeg; the mean
                          change between frames = movement (a 3-hour VOD ≈ 22K tiny frames, low RAM)
    Motion                the curve (+ JSON cache)
    MotionHype(motion)    ranks every 3-second window against the SAME video (percentile, so a calm
                          podcast and a chaotic IRL stream both get their own "big")
    with_motion(hype, m)  the audio Hype + movement tags in one object for moments.find_moments

Camera cuts also change the whole picture — single-frame jumps are ignored (a cut is one spike; a
jump / chase is sustained movement over several frames).
"""

import json
import logging
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

HOP = 0.5  # seconds per measurement (2 frames a second)
WIDTH, HEIGHT = 160, 90  # tiny frames: movement, not detail
_WINDOW = 6  # 6 × 0.5 s = a 3-second window for "sustained" movement


@dataclass
class Motion:
    """Picture change every HOP seconds for a whole video."""

    hop: float
    values: list[float]

    def save(self, path: Path) -> None:
        """Write to JSON."""
        path.write_text(json.dumps(asdict(self)), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Motion":
        """Read back from JSON."""
        return cls(**json.loads(path.read_text(encoding="utf-8")))


def measure(video: Path) -> Motion:
    """Stream tiny grey frames through ffmpeg and measure the change between them."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video),
        "-vf", f"fps={1 / HOP},scale={WIDTH}:{HEIGHT},format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]  # fmt: skip
    size = WIDTH * HEIGHT
    values: list[float] = []
    prev: np.ndarray | None = None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(size)
            if len(raw) < size:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).astype(np.int16)
            values.append(0.0 if prev is None else float(np.mean(np.abs(frame - prev))))
            prev = frame
    return Motion(hop=HOP, values=values)


def load_or_measure(video: Path, cache: Path) -> Motion:
    """Measured once per video, then read from `cache`."""
    if cache.is_file():
        try:
            return Motion.load(cache)
        except (OSError, ValueError, TypeError):
            log.debug("Motion cache unreadable, measuring again", exc_info=True)
    m = measure(video)
    cache.parent.mkdir(parents=True, exist_ok=True)
    m.save(cache)
    return m


def _despike(values: list[float]) -> np.ndarray:
    """Remove one-sample spikes (camera cuts): each value can't exceed the larger of its neighbours."""
    v = np.array(values, dtype=float)
    if len(v) < 3:
        return v
    left, right = np.roll(v, 1), np.roll(v, -1)
    left[0], right[-1] = v[0], v[-1]
    return np.minimum(v, np.maximum(left, right))


class MotionHype:
    """Sustained movement ranked within the same video (0–100 percentile per 3-second window)."""

    def __init__(self, motion: Motion) -> None:
        self.hop = motion.hop
        v = _despike(motion.values)
        if len(v) == 0:
            self.pct = np.zeros(0)
            return
        k = min(_WINDOW, len(v))
        sustained = np.convolve(v, np.ones(k) / k, mode="same")
        order = sustained.argsort().argsort()
        self.pct = order / max(1, len(order) - 1) * 100

    def peak(self, start: float, end: float) -> float:
        """Highest movement percentile inside [start, end] (0 when unknown)."""
        a, b = int(start / self.hop), max(int(start / self.hop) + 1, int(end / self.hop))
        part = self.pct[a:b]
        return float(part.max()) if len(part) else 0.0

    def tag(self, start: float, end: float) -> str:
        """'(BIG MOVEMENT top 3%)' for the top 5% of the video, else ''."""
        p = self.peak(start, end)
        if p >= 97:
            return f"(BIG MOVEMENT top {max(1, round(100 - p))}%: jumping/running/falling?)"
        if p >= 95:
            return "(LOTS OF MOVEMENT)"
        return ""


class _WithMotion:
    """The audio Hype + movement tags: same methods moments.find_moments uses."""

    def __init__(self, hype, motion: MotionHype) -> None:  # noqa: ANN001 - audio.energy.Hype | None
        self._hype, self._motion = hype, motion

    def tag(self, start: float, end: float) -> str:
        """Audio tag + movement tag (either may be empty)."""
        parts = [self._hype.tag(start, end) if self._hype else "", self._motion.tag(start, end)]
        return " ".join(p for p in parts if p)

    def summary(self, start: float, end: float) -> str:
        """Audio summary + the movement peak of the range."""
        audio = self._hype.summary(start, end) if self._hype else "audio: not measured"
        return f"{audio}; movement peak: top {max(1, round(100 - self._motion.peak(start, end)))}%"

    def __getattr__(self, name: str):  # noqa: ANN204 - everything else is the audio Hype's
        if self._hype is None:
            raise AttributeError(name)
        return getattr(self._hype, name)


def with_motion(hype, motion: Motion):  # noqa: ANN001, ANN201
    """Combine an audio Hype (or None) with a Motion curve for moment picking."""
    return _WithMotion(hype, MotionHype(motion))
