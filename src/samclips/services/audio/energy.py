"""
audio/energy.py — give Claude "ears".

Claude only reads text, so "why are the tigers in a cage?" looks calm even when Speed is
SCREAMING it. This module measures the audio and writes short tags into the transcript Claude reads.

How (calibrated on a real Speed GTA 6 VOD, 2026-11-20):
    1. measure()     every 0.5 s: loudness (dB) + brightness (spectral centroid, Hz); streamed through
                     ffmpeg 1 minute at a time (a 35-min video takes ~3.5 s, 10 hours ~1 min, little RAM)
    2. Hype curve    single loud peaks are useless (YouTube's compression makes every minute peak
                     at +12 dB), so we measure SUSTAINED energy: the share of each 10-second window
                     spent in the video's loudest 10% → then rank every moment against the SAME video
                     (0–100 percentile). This adapts per creator: Speed's "normal" is already loud.
                     Tested: tiger scream = top 1%, a calm minute = ~50th percentile.
    3. Tags          EXTREME (≥98th pct) / HIGH (≥90th pct) energy, "screaming" when it's also bright
                     (high-pitched), plus separate lines for loud stretches with NO words (screams or
                     laughs Whisper skipped).
"""

import json
import logging
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SR = 16_000  # sample rate used for analysis
HOP = 0.5  # seconds per measurement
_FRAME = int(SR * HOP)
_CHUNK_SEC = 60  # how much audio is analysed at once
_WINDOW = 20  # 20 × 0.5 s = 10-second window for "sustained" energy
_BRIGHT_HZ = 1500.0  # above this the loud sound is high-pitched (screams, shrieks)
_MIN_DENSITY = 0.3  # a 10 s window needs ≥30% "hot" half-seconds before it can be tagged at all


@dataclass
class Energy:
    """Loudness + brightness every HOP seconds for a whole video."""

    hop: float
    db: list[float]
    centroid: list[float]

    def save(self, path: Path) -> None:
        """Write to JSON (≈1 MB for 10 hours)."""
        path.write_text(json.dumps(asdict(self)), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Energy":
        """Read back from JSON."""
        return cls(**json.loads(path.read_text(encoding="utf-8")))


def measure(video: Path) -> Energy:
    """Stream the video's audio through ffmpeg and measure each half second."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SR),
        "-f",
        "s16le",
        "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    db: list[float] = []
    centroid: list[float] = []
    freqs = np.fft.rfftfreq(_FRAME, d=1 / SR)  # frequency of each FFT bin
    assert proc.stdout is not None
    try:
        while True:
            # Read one minute of 16-bit samples
            raw = proc.stdout.read(SR * 2 * _CHUNK_SEC)
            if not raw:
                break
            samples = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
            n = len(samples) // _FRAME
            if n == 0:
                continue
            frames = samples[: n * _FRAME].reshape(n, _FRAME)
            # Loudness: RMS → decibels
            rms = np.sqrt(np.mean(frames**2, axis=1))
            db.extend(np.round(20 * np.log10(np.maximum(rms, 1e-6)), 1).tolist())
            # Brightness: "centre of mass" of the spectrum (screams are bright, explosions are dark)
            mag = np.abs(np.fft.rfft(frames, axis=1))
            cen = (mag * freqs).sum(axis=1) / np.maximum(mag.sum(axis=1), 1e-9)
            centroid.extend(np.round(cen).tolist())
    finally:
        proc.stdout.close()
        proc.wait()
    log.debug("Audio energy measured: %.0f min", len(db) * HOP / 60)
    return Energy(hop=HOP, db=db, centroid=centroid)


class Hype:
    """
    The video's sustained-energy curve, ranked 0–100 against itself.

        rank[i]    percentile of the energy around half-second i (99 = top 1% of this video)
        bright[i]  True if that energy is high-pitched (screaming/shrieking rather than booming)
    """

    def __init__(self, energy: Energy) -> None:
        self.hop = energy.hop
        db = np.array(energy.db, dtype=float)
        cen = np.array(energy.centroid, dtype=float)
        n = db.size
        if n < _WINDOW:
            self.rank = np.zeros(n)
            self.bright = np.zeros(n, dtype=bool)
            return
        voiced = db > -50
        if voiced.sum() < 10:
            self.rank = np.zeros(n)
            self.bright = np.zeros(n, dtype=bool)
            return
        rel = db - np.median(db[voiced])
        # "Hot" = among this video's loudest 10% of half-seconds
        hot = (rel >= np.percentile(rel[voiced], 90)).astype(float)
        hot_bright = ((hot > 0) & (cen >= _BRIGHT_HZ)).astype(float)
        # Share of each 10-second window that is hot (sustained energy)
        kernel = np.ones(_WINDOW) / _WINDOW
        density = np.convolve(hot, kernel, "same")
        bright_density = np.convolve(hot_bright, kernel, "same")
        # Rank every moment against the whole video (0–100). Ties get the MIDDLE rank of their group,
        # so a long plateau of ordinary talking doesn't all count as "top 10%".
        order = np.sort(density)
        below = np.searchsorted(order, density, side="left")
        upto = np.searchsorted(order, density, side="right")
        rank = (below + upto) / 2 / n * 100
        # A window must also be genuinely busy (≥30% of it in the loudest 10%) to count as energetic
        self.rank = np.where(density >= _MIN_DENSITY, rank, np.minimum(rank, 50.0))
        # Mostly high-pitched energy → screaming/shrieking
        self.bright = bright_density >= 0.7 * np.maximum(density, 1e-9)

    def _slice(self, start: float, end: float) -> slice:
        return slice(max(0, int(start / self.hop)), max(0, int(end / self.hop)) + 1)

    def peak(self, start: float, end: float) -> tuple[float, bool]:
        """Highest rank in [start, end) and whether it was screaming-type energy."""
        s = self._slice(start, end)
        part = self.rank[s]
        if part.size == 0:
            return 0.0, False
        i = int(np.argmax(part))
        return float(part[i]), bool(self.bright[s][i])

    def tag(self, start: float, end: float) -> str:
        """Text tag for a transcript line: '(EXTREME ENERGY: screaming) ', '(HIGH ENERGY: loud) ' or ''."""
        rank, bright = self.peak(start, end)
        kind = "screaming/yelling" if bright else "loud reaction"
        if rank >= 98:
            return f"(EXTREME ENERGY top {max(1, 100 - rank):.0f}%: {kind}) "
        if rank >= 90:
            return f"(HIGH ENERGY: {kind}) "
        return ""

    def wordless_bursts(
        self, words_spans: list[tuple[float, float]], min_rank: float = 95
    ) -> list[tuple[float, float, bool]]:
        """Very energetic stretches where nobody is speaking (screams, laughs, explosions Whisper skipped)."""
        talking = np.zeros(self.rank.size, dtype=bool)
        for a, b in words_spans:
            talking[self._slice(a - 0.5, b + 0.5)] = True
        hot = (self.rank >= min_rank) & ~talking
        bursts = []
        i = 0
        while i < hot.size:
            if hot[i]:
                j = i
                while j + 1 < hot.size and hot[j + 1]:
                    j += 1
                if (j - i + 1) * self.hop >= 1.0:  # at least 1 second
                    bursts.append((i * self.hop, (j + 1) * self.hop, bool(self.bright[i : j + 1].mean() > 0.5)))
                i = j + 1
            else:
                i += 1
        return bursts

    def summary(self, start: float, end: float) -> str:
        """One-line audio description of a clip range (for the judge round)."""
        s = self._slice(start, end)
        part = self.rank[s]
        if part.size == 0:
            return "audio: unknown"
        rank, bright = self.peak(start, end)
        high_sec = float((part >= 90).sum() * self.hop)
        return (
            f"audio energy: peak top {max(1, 100 - rank):.0f}% of this video"
            f"{' (screaming/yelling)' if bright else ''}, {high_sec:.0f}s of high energy"
        )


def load_or_measure(video: Path, cache: Path) -> Energy:
    """Energy timeline for a video, measured once and cached next to the transcript."""
    if cache.exists():
        return Energy.load(cache)
    energy = measure(video)
    energy.save(cache)
    return energy
