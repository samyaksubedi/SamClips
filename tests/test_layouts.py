"""
tests/test_layouts.py — Phase 2a layout maths (no video files needed).
"""

from samclips.core.ffmpeg import VideoInfo
from samclips.services.render import layouts
from samclips.services.vision.analyzer import Segment, _split_at_cuts, _two_people
from samclips.services.vision.faces import FaceBox

# A normal 1080p landscape source
INFO = VideoInfo(width=1920, height=1080, duration=600, fps=30, has_audio=True)


def test_split_at_cuts_never_makes_tiny_pieces() -> None:
    """Ranges split at camera cuts, but a cut 0.1s from a range edge is ignored."""
    pieces = _split_at_cuts([(0.0, 10.0)], cuts=[4.0, 9.95])
    assert pieces == [(0.0, 4.0), (4.0, 10.0)]


def test_x_expression_interpolates_and_clips() -> None:
    """Tracking expression starts at the first keyframe and is clipped inside the frame."""
    expr = layouts._x_expression([[10.0, 100.0], [11.0, 300.0]], seg_start=10.0, max_x=1312)
    assert expr.startswith("clip(") and expr.endswith(",0,1312.0)")
    assert "lt(t,1.000)" in expr  # second keyframe at local time 1.0s


def test_facecam_top_height_bounds() -> None:
    """Webcam area keeps its shape but stays between 480 and 760 px tall."""
    assert layouts.facecam_top_height([0, 0, 400, 225]) == 606  # 16:9 cam → 1080x606
    assert layouts.facecam_top_height([0, 0, 400, 400]) == 760  # square cam capped
    assert layouts.facecam_top_height([0, 0, 800, 200]) == 480  # very wide cam floored


def test_facecam_split_builds_cam_and_gameplay() -> None:
    """The split layout crops the cam, crops gameplay, and stacks them."""
    seg = Segment(0, 5, "facecam_split", {"cam": [40, 700, 560, 320]})
    lines = layouts.build(seg, INFO, "s0", "v0")
    joined = ";".join(lines)
    assert "vstack=inputs=2" in joined and "cas=" in joined
    assert lines[-1].endswith("[v0]")


def test_caption_y_on_seam_for_split() -> None:
    """Captions move to the seam when the clip is mostly facecam_split."""
    segs = [Segment(0, 8, "facecam_split", {"cam": [0, 0, 400, 225]}), Segment(8, 9, "fit_blur")]
    assert layouts.caption_y_for(segs) == 606


def test_two_people_detected() -> None:
    """Two similar faces far apart in most samples → dual layout positions (left first)."""
    left, right = FaceBox(0.15, 0.3, 0.08, 0.14, 0.9), FaceBox(0.70, 0.3, 0.08, 0.14, 0.9)
    pair = _two_people([(t, [right, left]) for t in range(10)])
    assert pair is not None and pair[0][0] < pair[1][0]
