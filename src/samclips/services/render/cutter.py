"""
render/cutter.py — silence removal maths (pure functions, easy to test).

Idea: inside a moment, keep only the parts where someone is speaking. Pauses longer
than `max_gap` seconds are cut out, which makes clips feel faster and punchier.
Because cutting shifts time, word timestamps must be remapped to the new timeline
so captions stay in sync.
"""

from samclips.services.transcribe.schemas import Word

# A "range" is (start_seconds, end_seconds) in the SOURCE video
Range = tuple[float, float]


def build_keep_ranges(
    words: list[Word], start: float, end: float, *, max_gap: float, pad: float = 0.08, max_ranges: int = 60
) -> list[Range]:
    """
    Return the time ranges to keep between `start` and `end`.

    * words closer together than `max_gap` are merged into one range
    * each range gets `pad` seconds of breathing room on both sides
    * if there would be too many tiny cuts (> max_ranges), the gap is relaxed
      so ffmpeg's filter stays reasonable
    """
    inside = [w for w in words if w.start >= start and w.end <= end]
    # No words → keep the whole moment as-is
    if not inside:
        return [(start, end)]

    # Merge words into speaking ranges separated by long pauses
    ranges: list[list[float]] = [[inside[0].start, inside[0].end]]
    for w in inside[1:]:
        if w.start - ranges[-1][1] <= max_gap:
            ranges[-1][1] = w.end  # same range continues
        else:
            ranges.append([w.start, w.end])  # pause too long → new range

    # Too many cuts → try again with a bigger allowed gap
    if len(ranges) > max_ranges:
        return build_keep_ranges(words, start, end, max_gap=max_gap * 1.5, pad=pad, max_ranges=max_ranges)

    # Add padding, never going outside [start, end], and merge ranges that now touch
    padded: list[Range] = []
    for a, b in ranges:
        a, b = max(start, a - pad), min(end, b + pad)
        if padded and a <= padded[-1][1]:
            padded[-1] = (padded[-1][0], max(padded[-1][1], b))
        else:
            padded.append((a, b))
    return padded


def remap_time(t: float, ranges: list[Range]) -> float | None:
    """
    Convert a source-video time to the time in the cut clip.

    Returns None if `t` falls inside a removed pause.
    """
    elapsed = 0.0
    for a, b in ranges:
        if a <= t <= b:
            # Round to milliseconds so float noise (1.2000000002) never leaks into captions
            return round(elapsed + (t - a), 3)
        elapsed += b - a
    return None


def remap_words(words: list[Word], ranges: list[Range]) -> list[Word]:
    """Move every word inside the kept ranges onto the new (cut) timeline."""
    result: list[Word] = []
    for w in words:
        new_start = remap_time(w.start, ranges)
        new_end = remap_time(w.end, ranges)
        # Skip words that were (partly) cut away
        if new_start is None or new_end is None:
            continue
        result.append(Word(text=w.text, start=round(new_start, 3), end=round(new_end, 3)))
    return result


def remap_words_ordered(words: list[Word], pieces: list[Range]) -> list[Word]:
    """
    Like remap_words, but `pieces` are played in the GIVEN order and may repeat source time
    (cold open: the payoff plays first, then again later in context).

    Each piece is appended to the output timeline one after another; every word inside a
    piece gets a copy at its position in that piece.
    """
    result: list[Word] = []
    offset = 0.0
    for a, b in pieces:
        # Words fully inside this piece, shifted to the piece's place in the output
        for w in words:
            if a <= w.start and w.end <= b:
                result.append(Word(text=w.text, start=round(offset + w.start - a, 3), end=round(offset + w.end - a, 3)))
        offset += b - a
    return result


def intersect(ranges: list[Range], window: Range) -> list[Range]:
    """The parts of `ranges` that fall inside `window` (used to cut the teaser from kept ranges)."""
    wa, wb = window
    return [(max(a, wa), min(b, wb)) for a, b in ranges if min(b, wb) - max(a, wa) > 0.05]


def total_duration(ranges: list[Range]) -> float:
    """Length of the final clip after cutting."""
    return sum(b - a for a, b in ranges)
