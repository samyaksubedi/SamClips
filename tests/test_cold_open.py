"""
tests/test_cold_open.py — cold open (payoff first, then rewind) logic.
"""

from samclips.services.moments.service import MomentPick, clean_teaser
from samclips.services.render.cutter import remap_words_ordered
from samclips.services.render.service import _teaser_pieces
from samclips.services.transcribe.schemas import Word
from samclips.services.vision.analyzer import Segment


def _words(n: int, step: float = 0.5) -> list[Word]:
    """n evenly spaced words starting at 0s."""
    return [Word(text=f"w{i}", start=i * step, end=i * step + 0.4) for i in range(n)]


def test_payoff_words_appear_twice_in_order() -> None:
    """Teaser [10,12) plays first, then the moment [0,20): payoff words show at the start AND later."""
    words = _words(40)
    out = remap_words_ordered(words, [(10.0, 12.0), (0.0, 20.0)])
    assert out[0].text == "w20" and out[0].start == 0.0  # teaser starts with the payoff word
    later = [w for w in out if w.text == "w20"]
    assert len(later) == 2 and later[1].start == 12.0  # 2s teaser + 10s into the moment


def test_clean_teaser_rejects_payoff_at_clip_start() -> None:
    """A 'payoff' in the first 3 seconds isn't a flash-forward → no cold open."""
    pick = MomentPick(start=0.0, end=30.0, teaser_start=1.0, teaser_end=3.0)
    assert clean_teaser(pick, _words(60)) == (None, None)


def test_clean_teaser_snaps_and_limits_length() -> None:
    """A 10-second payoff is cut to ~5 seconds and snapped to whole words."""
    pick = MomentPick(start=0.0, end=30.0, teaser_start=15.0, teaser_end=25.0)
    t_a, t_b = clean_teaser(pick, _words(60))
    assert t_a is not None and 14.8 <= t_a <= 15.0 and t_b - t_a <= 6.0


def test_teaser_pieces_keep_layouts() -> None:
    """Teaser pieces are cut from the moment's segments and keep their layout."""
    segs = [Segment(0, 10, "face_track"), Segment(10, 20, "facecam_split", {"cam": [0, 0, 10, 10]})]
    pieces = _teaser_pieces(segs, (8.0, 12.0))
    assert [(p.seg.a, p.seg.b, p.seg.layout) for p in pieces] == [(8.0, 10, "face_track"), (10, 12.0, "facecam_split")]
    assert all(p.input_index == 1 and p.input_start == 8.0 for p in pieces)
