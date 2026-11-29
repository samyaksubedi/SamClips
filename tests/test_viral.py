"""
tests/test_viral.py — viral signatures from handed-in clips + movement tags (PLAN H).
"""

import json

import pytest

from samclips import config
from samclips.core import db
from samclips.core.ffmpeg import run_ffmpeg
from samclips.core.models import Creator
from samclips.services import playbook, viral
from samclips.services.transcribe.schemas import Transcript, Word
from samclips.services.vision import motion


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB with creator 'speed'."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    with db.session_scope() as s:
        s.add(Creator(slug="speed", name="IShowSpeed"))
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_signals_find_the_loud_moving_peak() -> None:
    """Quiet + still for 3 s, then loud + moving at 3.5 s → peak there, jump + movement + words + silence."""
    db_curve = [-30.0] * 20
    db_curve[5:7] = [-45.0, -45.0]  # a beat of silence right before
    db_curve[7:9] = [-8.0, -6.0]
    mot = [1.0] * 20
    mot[7:9] = [12.0, 14.0]
    cen = [800.0] * 20
    cen[7:9] = [2500.0, 2600.0]
    words = [Word(text="why", start=1.0, end=1.2), Word(text="is", start=1.3, end=1.4),
             Word(text="NO", start=3.4, end=3.6), Word(text="WAY", start=3.7, end=3.9)]  # fmt: skip
    s = viral.signals_from(10.0, db_curve, cen, mot, words, [(3.5, 0.25), (8.0, 0.1)])
    assert 3.0 <= s["peak_sec"] <= 4.0 and s["peak_share"] < 0.5
    assert s["loud_jump_db"] >= 6 and s["screaming"] and s["silence_before"]
    assert s["motion_ratio"] >= 2 and s["face_size"] == 0.25
    assert "NO WAY" in s["words_at_peak"]


def _example(slug: str, name: str, **signals) -> None:
    """Write an analysed example's json directly (as analyse() would)."""
    folder = viral.examples_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps({"name": name, "status": "done", **signals}), encoding="utf-8")


def test_signature_from_examples_reaches_claude(temp) -> None:  # noqa: ANN001
    """Three examples with loud jumps + movement → those are the signature, in the playbook prompt."""
    for i, (peak, words) in enumerate([(3.0, "no way bro"), (2.5, "bro what"), (4.0, "no way")]):
        _example("speed", f"{i:010d}", peak_sec=peak, peak_share=0.2, loud_jump_db=9, screaming=True,
                 motion_ratio=3.0, face_size=0.1, silence_before=False, question_before=False,
                 words_at_peak=words)  # fmt: skip
    sig = viral.signature("speed")
    assert sig["examples"] == 3 and sig["peak_sec"] == 3.0
    assert sig["loud_jump"] == 1.0 and sig["big_movement"] == 1.0 and sig["close_face"] == 0.0
    assert "bro" in sig["peak_words"] and "way" in sig["peak_words"]
    assert viral.wants_motion("speed")
    text = playbook.prompt_block("speed")
    assert text and "Viral signature" in text and "big body movement" in text and "close to the camera" not in text


def test_bad_inputs_are_refused(temp) -> None:  # noqa: ANN001
    """Unknown creator, a non-link, odd slugs / names never touch the disk."""
    with pytest.raises(ValueError):
        viral.add_link("nobody", "https://x.com/v")
    with pytest.raises(ValueError):
        viral.add_link("speed", "not a link")
    with pytest.raises(ValueError):
        viral.examples_dir("../etc")
    with pytest.raises(ValueError):
        viral.remove("speed", "../../x")


def test_motion_measure_sees_movement(tmp_path) -> None:  # noqa: ANN001
    """A still picture for 2 s, then a moving test pattern → the movement curve rises; tags mark it."""
    still, moving, both = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "c.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=320x180:d=2:r=30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(still)])  # fmt: skip
    run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=2:r=30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(moving)])  # fmt: skip
    (tmp_path / "list.txt").write_text(f"file '{still.as_posix()}'\nfile '{moving.as_posix()}'\n", encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(tmp_path / "list.txt"), "-c", "copy", str(both)])
    m = motion.measure(both)
    assert len(m.values) >= 7
    first, last = sum(m.values[1:4]) / 3, sum(m.values[-3:]) / 3
    assert last > first + 1
    hype = motion.MotionHype(m)
    assert hype.peak(2.5, 4.0) > hype.peak(0.5, 1.5)
    combined = motion.with_motion(None, m)
    assert combined.tag(0.5, 1.5) == ""


def test_measure_signals_end_to_end(temp, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """A real clip (quiet → loud tone + moving picture) through the whole analysis (Whisper stubbed)."""
    from samclips.services.transcribe import service as whisper

    clip = tmp_path / "ex.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=320x180:d=3:r=30", "-f", "lavfi", "-i",
                "sine=f=300:d=3,volume=0.02", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(tmp_path / "q.mp4")])  # fmt: skip
    run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=2:r=30", "-f", "lavfi", "-i",
                "sine=f=2400:d=2,volume=0.9", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(tmp_path / "l.mp4")])  # fmt: skip
    parts = "".join(f"file '{(tmp_path / n).as_posix()}'\n" for n in ("q.mp4", "l.mp4"))
    (tmp_path / "l.txt").write_text(parts, encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(tmp_path / "l.txt"), "-c", "copy", str(clip)])
    monkeypatch.setattr(whisper, "transcribe", lambda v, out, language=None: Transcript(
        language="en", duration=5, segments=[], words=[Word(text="NO", start=3.2, end=3.5)]))
    s = viral.measure_signals(clip, tmp_path / "t.json")
    assert s["peak_sec"] is not None and s["peak_sec"] >= 2.5
    assert s["loud_jump_db"] >= 6 and s["motion_ratio"] >= 2
