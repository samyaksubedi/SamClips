"""
live/audio_spikes.py — the live "ears": find SUSTAINED screaming / laughing while recording.

Why: chat spikes miss moments chat doesn't react to (slow chat, YouTube's capped "Top chat",
chat delay). The streamer's own voice going wild is the second-best "something happened" signal.

How (same idea as audio/energy.py for VODs, but rolling, so it works while the stream is live):
    1. LiveAudio.update()  every scan, cut the newly recorded audio (stream copy, cheap) and measure
                           loudness + brightness every 0.5 s → one growing curve for the session
    2. detect()            "loud" = the stream's own loudest 10% over the PREVIOUS 10 minutes (adapts
                           to each streamer and to the game's volume); a moment is hot when ≥ 60% of a
                           10-second window is loud — a single bang or a short shout doesn't count
    3. hot windows close together merge into one AudioSpike; score = how sustained it was
"""

import logging
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from samclips.services.audio import energy as energy_mod

log = logging.getLogger(__name__)

HOP = energy_mod.HOP  # 0.5 s per measurement
HISTORY_SEC = 600.0  # "normal" loudness = the previous 10 minutes
MIN_HISTORY_SEC = 180.0  # no audio spikes before 3 minutes of stream are measured
WINDOW_SEC = 10.0  # sustained = judged over 10-second windows
MIN_DENSITY = 0.6  # ≥ 60% of the window in the stream's loudest 10% (calibrated, see PLAN 5b)
BRIGHT_HZ = 1500.0  # high-pitched energy (screams/shrieks) vs booming (explosions, music)
MERGE_GAP = 10.0  # hot windows closer than this are one spike
UPDATE_MIN_SEC = 30.0  # measure new audio at most every 30 s


@dataclass
class AudioSpike:
    """A stretch of sustained loud voice/sound (seconds from the recording start)."""

    start: float
    end: float
    peak: float
    density: float  # share of the busiest 10 s window that was loud (0–1)
    screaming: bool  # mostly high-pitched → screaming/shrieking rather than booming
    score: float  # 0–100, how sustained (used like the chat spike score)

    def clip_window(self, before: float = 60.0, after: float = 25.0) -> tuple[float, float]:
        """Video range to clip: the reaction is the payoff, so keep the setup before it."""
        return max(0.0, self.start - before), self.end + after

    def to_dict(self) -> dict:
        """Plain dict for JSON."""
        return asdict(self)


def detect(db: list[float] | np.ndarray, centroid: list[float] | np.ndarray, hop: float = HOP) -> list[AudioSpike]:
    """
    Find sustained loud stretches. Each half-second is compared with the loudest 10% of the
    PREVIOUS 10 minutes, so it works on a growing live curve (no future data needed).
    """
    db = np.asarray(db, dtype=float)
    cen = np.asarray(centroid, dtype=float)
    n = db.size
    first = int(MIN_HISTORY_SEC / hop)
    if n <= first:
        return []
    hist = int(HISTORY_SEC / hop)
    block = int(60 / hop)  # loud threshold recomputed once per minute (cheap, smooth enough)
    hot = np.zeros(n)
    for b0 in range(first, n, block):
        past = db[max(0, b0 - hist) : b0]
        voiced = past[past > -50]
        if voiced.size < 60:  # mostly silence so far → can't judge "loud"
            continue
        thr = np.percentile(voiced, 90)
        seg = db[b0 : b0 + block]
        hot[b0 : b0 + block] = (seg >= thr) & (seg > -50)
    win = int(WINDOW_SEC / hop)
    kernel = np.ones(win) / win
    density = np.convolve(hot, kernel, "same")
    bright = np.convolve(hot * (cen >= BRIGHT_HZ), kernel, "same")

    # Group hot windows into spikes
    spikes: list[AudioSpike] = []
    idx = np.flatnonzero(density >= MIN_DENSITY)
    group: list[int] = []

    def close() -> None:
        if not group:
            return
        g = np.array(group)
        peak_i = int(g[np.argmax(density[g])])
        d = float(density[peak_i])
        spikes.append(
            AudioSpike(
                start=round(max(0.0, g[0] * hop - WINDOW_SEC / 2), 1),
                end=round(g[-1] * hop + WINDOW_SEC / 2, 1),
                peak=round(peak_i * hop, 1),
                density=round(d, 2),
                screaming=bool(bright[peak_i] >= 0.6 * max(d, 1e-9)),
                score=round(d * 100, 1),
            )
        )
        group.clear()

    for i in idx:
        if group and (i - group[-1]) * hop > MERGE_GAP:
            close()
        group.append(int(i))
    close()
    return spikes


class LiveAudio:
    """The growing loudness curve of one recording (index i = origin + i × 0.5 s)."""

    def __init__(self, origin: float) -> None:
        self.origin = origin
        self.db: list[float] = []
        self.centroid: list[float] = []
        self.last_update = 0.0

    @property
    def until(self) -> float:
        """Wall time up to which audio has been measured."""
        return self.origin + len(self.db) * HOP

    def update(self, recorder, now: float) -> bool:  # noqa: ANN001 - Recorder (avoid import cycle)
        """
        Measure audio recorded since the last update (cut with stream copy → ffmpeg decode).
        Returns True if new audio was added. Gaps (reconnects) are filled with silence.
        """
        if now - self.last_update < UPDATE_MIN_SEC:
            return False
        self.last_update = now
        w1 = recorder.recorded_until()
        w0 = max(self.until, self.origin)
        if w1 - w0 < 10:
            return False
        with tempfile.TemporaryDirectory(prefix="samclips_audio_") as tmp:
            piece = recorder.cut(w0, w1, Path(tmp) / "a.mp4")
            if piece is None:
                return False
            try:
                measured = energy_mod.measure(piece)
            except Exception:  # pragma: no cover - ffmpeg/IO dependent
                log.exception("Live audio measure failed")
                return False
        # Place the new values at their wall-clock position (pad gaps with silence)
        start_i = int(round((w0 - self.origin) / HOP))
        if start_i > len(self.db):
            pad = start_i - len(self.db)
            self.db.extend([-90.0] * pad)
            self.centroid.extend([0.0] * pad)
        del self.db[start_i:], self.centroid[start_i:]
        self.db.extend(measured.db)
        self.centroid.extend(measured.centroid)
        return True

    def spikes(self) -> list[AudioSpike]:
        """Audio spikes found so far (seconds from the recording start)."""
        return detect(self.db, self.centroid)
