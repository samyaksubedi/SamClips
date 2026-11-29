"""
tests/test_tracking.py — better framing (PLAN G): body fallback, active speaker, Studio auto-frame.
"""

import numpy as np

from samclips.core.ffmpeg import VideoInfo
from samclips.services.studio import autoframe
from samclips.services.studio.schemas import Project, SourceVideo
from samclips.services.vision import analyzer
from samclips.services.vision.bodies import BodyDetector
from samclips.services.vision.faces import FaceBox

INFO = VideoInfo(width=1920, height=1080, duration=60, fps=30, has_audio=True)


def _face(cx: float, w: float = 0.08) -> FaceBox:
    """A face of width `w` centred at cx (normalised)."""
    return FaceBox(cx - w / 2, 0.3, w, w * 1.6, 0.9)


def test_no_face_but_a_person_follows_the_body() -> None:
    """Faces missing in a shot, a person found in most frames → face_track on the body, not fit_blur."""
    samples = [(i / 3, []) for i in range(12)]
    bodies = {t: [_face(0.7, 0.12)] for t, _ in samples[:10]}
    layout, params = analyzer._plan_shot(samples, INFO, None, {"bodies": bodies})
    assert layout == "face_track" and params["follow"] == "body"
    # The window is centred near the person (x ≈ 0.7 · 1920 − crop/2)
    crop_w = 1080 * 9 / 16
    assert abs(params["keyframes"][-1][1] - (0.7 * 1920 - crop_w / 2)) < 120
    # Nobody at all → still the blurred full frame
    assert analyzer._plan_shot(samples, INFO, None, {"bodies": {}})[0] == "fit_blur"


def test_active_speaker_switches_with_a_hold() -> None:
    """Three people: the window goes to whoever's mouth moves while words are spoken, not instantly back."""
    faces = [_face(0.2), _face(0.5), _face(0.8)]
    samples = [(i / 3, faces) for i in range(24)]  # 8 s
    motion = {}
    for t, _f in samples:
        talker = 0.2 if t < 4 else 0.8  # left talks for 4 s, then right
        motion[t] = [(f.cx, 9.0 if f.cx == talker else 1.0) for f in faces]
    # A one-sample blip from the middle person right after the switch must not steal the window
    motion[samples[13][0]] = [(0.2, 1.0), (0.5, 20.0), (0.8, 9.0)]
    centres = analyzer._speaker_centres(samples, motion, speech=[(0, 8)])
    assert centres[3] == 0.2 and centres[-1] == 0.8
    assert centres[13] == 0.8  # held: the blip came < 1.5 s after the switch
    layout, params = analyzer._plan_shot(samples, INFO, None, {"motion": motion, "speech": [(0, 8)]})
    assert layout == "face_track" and params["follow"] == "speaker"


def test_silence_keeps_the_current_speaker() -> None:
    """No words spoken → mouth movement (chewing, laughing silently) doesn't switch the window."""
    faces = [_face(0.2), _face(0.8)] + [_face(0.5)]
    samples = [(i / 3, faces) for i in range(12)]
    motion = {t: [(0.2, 9.0), (0.5, 1.0), (0.8, 1.0)] for t, _ in samples[:6]}
    motion.update({t: [(0.2, 1.0), (0.5, 1.0), (0.8, 30.0)] for t, _ in samples[6:]})
    # Words end at 1.5 s (+0.3 s margin) → from 2.0 s on nobody speaks; the right face moving then
    # must not take the window
    centres = analyzer._speaker_centres(samples, motion, speech=[(0, 1.5)])
    assert centres[-1] == 0.2


def test_mouth_motion_is_measured_on_the_same_face() -> None:
    """A changed mouth patch scores higher than a still one; a far-away face isn't compared."""
    frame_a = np.zeros((288, 512, 3), dtype=np.uint8)
    frame_b = frame_a.copy()
    frame_b[100:140, 100:140] = 255  # the mouth area of the face below changes
    f = FaceBox(0.18, 0.2, 0.1, 0.25, 0.9)
    pa, pb = analyzer._mouth_patch(frame_a, f), analyzer._mouth_patch(frame_b, f)
    assert analyzer._patch_motion(pb, f.cx, [(f.cx, pa)]) > analyzer._patch_motion(pa, f.cx, [(f.cx, pa)])
    assert analyzer._patch_motion(pb, 0.9, [(f.cx, pa)]) == 0.0


def test_body_detector_runs_on_an_empty_frame() -> None:
    """No people in a blank frame (and no crash)."""
    assert BodyDetector().detect(np.zeros((288, 512, 3), dtype=np.uint8)) == []


def test_autoframe_puts_boxes_on_people_left_to_right(monkeypatch) -> None:  # noqa: ANN001
    """Split layout, two people found → box 1 on the left person, box 2 on the right one, boxes in frame."""
    p = Project(id="aaaaaaaa", source=SourceVideo(path="x.mp4", width=1920, height=1080, duration=30))
    p.framing.layout = "split"
    p.framing.crops[0].w = p.framing.crops[1].w = 0.3
    monkeypatch.setattr(autoframe, "_people", lambda _p: [(0.75, 0.4, 0.1), (0.25, 0.35, 0.08)])
    framed, found = autoframe.autoframe(p)
    a, b = framed.framing.crops[0], framed.framing.crops[1]
    assert found == 2
    assert abs((a.x + a.w / 2) - 0.25) < 1e-6 and abs((b.x + b.w / 2) - 0.75) < 1e-6
    assert all(0 <= c.x <= 1 - c.w and 0 <= c.y <= 1 for c in (a, b))
    monkeypatch.setattr(autoframe, "_people", lambda _p: [])
    assert autoframe.autoframe(p)[1] == 0
