"""tests/test_render_pieces.py — no slivers in a clip (clip #1's garbled opening, 2026-11-22)."""

from samclips.services.render import service
from samclips.services.vision.analyzer import Segment


def test_slivers_join_their_touching_neighbour() -> None:
    segs = [Segment(0, 4.6, "split"), Segment(4.6, 4.66, "track"), Segment(4.66, 8, "split"), Segment(9, 9.2, "split")]
    out = service.merge_slivers(segs)
    # 0.06 s sliver joined (layout of the longer piece); the untouched 0.2 s speech bit after a pause stays
    assert [(s.a, s.b, s.layout) for s in out] == [(0, 4.66, "split"), (4.66, 8, "split"), (9, 9.2, "split")]


def test_chopped_teaser_means_no_cold_open() -> None:
    """A teaser cut into many short bits (or < 1.5 s) is dropped; one smooth bit is kept."""
    choppy = [
        Segment(10, 11.5, "split"),
        Segment(12, 12.6, "split"),
        Segment(13, 13.5, "split"),
        Segment(14, 14.4, "split"),
    ]
    assert service._teaser_pieces(choppy, (10, 15)) == []
    smooth = [Segment(10, 14, "split"), Segment(14.5, 16, "split")]
    pieces = service._teaser_pieces(smooth, (10, 13))
    assert [(p.seg.a, p.seg.b) for p in pieces] == [(10, 13)]
    assert service._teaser_pieces(smooth, (10, 11)) == []  # 1 s: too short to tease
