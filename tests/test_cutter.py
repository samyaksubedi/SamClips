"""
tests/test_cutter.py — silence-removal maths (render/cutter.py).
"""

from samclips.services.render.cutter import build_keep_ranges, remap_time, remap_words, total_duration
from samclips.services.transcribe.schemas import Word


def _w(text: str, start: float, end: float) -> Word:
    """Shortcut to build a Word."""
    return Word(text=text, start=start, end=end)


def test_long_pause_is_cut() -> None:
    """A 2-second pause between words should split the clip into two kept ranges."""
    words = [_w("hello", 0.0, 0.5), _w("world", 0.6, 1.0), _w("again", 3.0, 3.5)]
    ranges = build_keep_ranges(words, 0.0, 4.0, max_gap=0.45, pad=0.0)
    assert ranges == [(0.0, 1.0), (3.0, 3.5)]
    assert total_duration(ranges) == 1.5


def test_short_pause_is_kept() -> None:
    """Pauses shorter than max_gap stay in the clip (one continuous range)."""
    words = [_w("a", 0.0, 0.4), _w("b", 0.7, 1.0)]
    assert build_keep_ranges(words, 0.0, 1.0, max_gap=0.45, pad=0.0) == [(0.0, 1.0)]


def test_remap_shifts_times_after_cut() -> None:
    """Words after a removed pause move earlier on the new timeline."""
    ranges = [(0.0, 1.0), (3.0, 3.5)]
    assert remap_time(3.2, ranges) == 1.2  # 1.0s of first range + 0.2s into the second
    assert remap_time(2.0, ranges) is None  # inside the removed pause
    moved = remap_words([_w("again", 3.0, 3.5)], ranges)
    assert moved[0].start == 1.0 and moved[0].end == 1.5


def test_no_words_keeps_everything() -> None:
    """Without words (music/gameplay), nothing is cut."""
    assert build_keep_ranges([], 5.0, 9.0, max_gap=0.45) == [(5.0, 9.0)]
