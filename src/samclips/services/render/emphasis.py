"""
render/emphasis.py — find the moments in a clip that deserve a zoom punch (+ boom sound).

Idea: viral edits punch in when the speaker gets LOUD (yelling, big reaction). We measure how
loud each spoken word is compared with the clip's typical speech level and pick the stand-out
words, spaced apart so it never feels spammy.

Everything works in two time systems:
    source time  = seconds in the original video (where we measure loudness)
    output time  = seconds in the finished clip (after silence cuts + cold open)
"""

import subprocess
from pathlib import Path

import numpy as np

from samclips.services.styles.schemas import PunchStyle
from samclips.services.transcribe.schemas import Word

# Sample rate used for loudness measurement (low is fine: we only need volume, not quality)
_SR = 16_000


def load_audio(video: Path, start: float, end: float) -> np.ndarray:
    """Mono float audio of [start, end] from the source, via ffmpeg (values -1..1)."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
        "-vn", "-ac", "1", "-ar", str(_SR), "-f", "s16le", "-",
    ]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def word_loudness(audio: np.ndarray, words: list[Word], audio_start: float) -> list[float]:
    """Loudness (dB, RMS) of each word; -100 for words outside the audio."""
    levels = []
    for w in words:
        a = int((w.start - audio_start) * _SR)
        b = int((w.end - audio_start) * _SR)
        chunk = audio[max(0, a) : max(0, b)]
        if chunk.size < 80:  # shorter than 5 ms → can't measure
            levels.append(-100.0)
            continue
        rms = float(np.sqrt(np.mean(chunk**2)))
        levels.append(20 * np.log10(max(rms, 1e-6)))
    return levels


def pick_loud_words(words: list[Word], levels: list[float], style: PunchStyle) -> list[Word]:
    """
    Choose the words that get a punch (source time).

    A word's "prominence" is how much it stands out, measured two ways (the bigger one counts):
        * vs the whole clip   — level minus the clip's median speech level
        * vs the last 3 s     — level minus the median of the words just before it
          (catches sudden yells from people who are loud all the time, like Speed)
    Rules: prominence ≥ style.loud_db, most prominent first, at least style.min_gap_sec apart,
    at most style.max_per_minute. If that finds too few, the next most prominent words
    (≥ 2 dB) fill up to ~one punch per 8 seconds, so energetic clips never feel flat.
    """
    valid = [(w, lv) for w, lv in zip(words, levels, strict=True) if lv > -90]
    if len(valid) < 5:
        return []
    median = float(np.median([lv for _, lv in valid]))

    # Prominence of each word (global and local, take the larger)
    scored: list[tuple[Word, float]] = []
    for i, (w, lv) in enumerate(valid):
        before = [l2 for w2, l2 in valid[max(0, i - 12) : i] if w.start - w2.start <= 3.0]
        local = float(np.median(before)) if len(before) >= 3 else median
        scored.append((w, max(lv - median, lv - local)))
    scored.sort(key=lambda x: x[1], reverse=True)

    # How many punches the clip may have / should at least have
    span = words[-1].end - words[0].start
    limit = max(1, int(style.max_per_minute * span / 60))
    minimum = min(limit, int(span / 8))

    chosen: list[Word] = []

    def try_add(threshold: float, cap: int) -> None:
        """Add the most prominent words above `threshold` (until `cap` punches), keeping the minimum gap."""
        for w, prom in scored:
            if len(chosen) >= cap or prom < threshold:
                break
            if all(abs(w.start - c.start) >= style.min_gap_sec for c in chosen):
                chosen.append(w)

    # Real stand-out words first (up to the limit), then top up with milder ones to the minimum
    try_add(style.loud_db, limit)
    try_add(2.0, minimum)
    return sorted(chosen, key=lambda w: w.start)


def to_output_times(source_times: list[float], pieces: list[tuple[float, float]]) -> list[float]:
    """
    Map source times onto the finished clip's timeline.

    `pieces` are the (source_start, source_end) ranges in PLAY ORDER (cold open first).
    A time inside a repeated range (teaser + context) maps to every place it is played.
    """
    out = []
    offset = 0.0
    for a, b in pieces:
        out += [round(offset + t - a, 3) for t in source_times if a <= t < b]
        offset += b - a
    return sorted(out)


def zoom_expression(
    times: list[float], zoom: float, attack: float = 0.08, release: float = 0.45, var: str = "t"
) -> str:
    """
    ffmpeg expression for the zoom factor over time:
    1.0 normally; at each punch it rises to `zoom` in `attack` seconds, then eases back.

    `var` is the filter's time variable name ("t" for most filters, "it" for zoompan).
    """
    if not times:
        return "1"
    amount = zoom - 1.0
    terms = []
    for t0 in times:
        rise = f"({var}-{t0:.3f})/{attack}"
        fall = f"1-({var}-{t0 + attack:.3f})/{release}"
        # between() limits each term to its own small time window → terms never stack up
        terms.append(
            f"if(between({var},{t0:.3f},{t0 + attack:.3f}),{rise},"
            f"if(between({var},{t0 + attack:.3f},{t0 + attack + release:.3f}),{fall},0))"
        )
    return f"1+{amount:.3f}*max(0,min(1,{'+'.join(terms)}))"
