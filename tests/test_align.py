"""
tests/test_align.py — caption timing helpers (no models, no GPU).
"""

from pathlib import Path

from samclips.services.render.sync_check import caption_groups
from samclips.services.transcribe import align
from samclips.services.transcribe.schemas import Word

ASS = r"""[Events]
Dialogue: 1,0:00:00.00,0:00:02.00,Hook,,0,0,0,,{\pos(540,230)}Speed can't let him spot the drone
Dialogue: 0,0:00:00.10,0:00:00.18,Caption,,0,0,0,,{\pos(540,760)}{\c&H0000FFFF\fscx80\fscy80\t(0,90,\fscx112\fscy112)}you{\c&H00FFFFFF\fscx100\fscy100} can't let
Dialogue: 0,0:00:00.18,0:00:00.38,Caption,,0,0,0,,{\pos(540,760)}you {\c&H0000FFFF\fscx80\fscy80\t(0,90,\fscx112\fscy112)}can't{\c&H00FFFFFF\fscx100\fscy100} let
Dialogue: 0,0:00:01.00,0:00:01.50,Caption,,0,0,0,,{\pos(540,760)}plain line
"""


def test_caption_groups_reads_the_highlighted_word(tmp_path: Path) -> None:
    """Pop captions: the lit-up word at the line's start; hook skipped; plain lines → first word."""
    f = tmp_path / "captions.ass"
    f.write_text(ASS, encoding="utf-8")
    assert caption_groups(f) == [(0.1, ["you"]), (0.18, ["can't"]), (1.0, ["plain"])]


def test_normalise_for_the_aligner() -> None:
    """Only a–z and apostrophes reach MMS_FA; numbers/emoji become empty (placed by neighbours)."""
    assert align._normalise("Don’t!") == "don't"
    assert align._normalise("GTA6") == "gta"
    assert align._normalise("30") == "" and align._normalise("💀") == ""


def test_fill_and_order_keeps_times_increasing() -> None:
    """A word aligned before the end of the previous one is pushed after it."""
    words = [Word(text="a", start=1.0, end=1.5), Word(text="b", start=1.2, end=1.3), Word(text="c", start=2.0, end=2.2)]
    align._fill_and_order(words, [0, 1, 2])
    assert words[1].start == 1.5 and words[1].end >= 1.55 and words[2].start == 2.0


def test_refine_words_never_breaks_on_errors(monkeypatch) -> None:  # noqa: ANN001
    """If audio/models fail, the original Whisper words come back unchanged."""
    words = [Word(text="hi", start=1.0, end=1.2), Word(text="there", start=1.3, end=1.6)]

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("no gpu")

    monkeypatch.setattr(align, "_load_audio", boom)
    assert align.refine_words(Path("x.mp4"), words, 0.5, 2.0) == words


def test_refine_words_rejects_big_jumps(monkeypatch) -> None:  # noqa: ANN001
    """A word the aligner moves by more than MAX_SHIFT_SEC keeps Whisper's time; small moves apply."""
    words = [Word(text="one", start=10.0, end=10.3), Word(text="two", start=10.4, end=10.7)]
    monkeypatch.setattr(align, "_load_audio", lambda *a, **k: None)
    # Times are relative to the padded window start (9.0): one → 10.1 (small move), two → 14.0 (jump)
    monkeypatch.setattr(align, "_align", lambda texts, audio: [(1.1, 1.35), (5.0, 5.3)])
    out = align.refine_words(Path("x.mp4"), words, 10.0, 11.0)
    assert out[0].start == 10.1 and out[1].start == 10.4


def test_resnap_widens_edges_to_precise_word_times() -> None:
    """A teaser whose last word really ends later is extended; ranges never shrink."""
    from samclips.services.render.service import _resnap

    old = [Word(text="i", start=4.0, end=4.1), Word(text="take", start=4.6, end=4.9)]
    new = [Word(text="i", start=4.3, end=4.4), Word(text="take", start=5.4, end=5.8)]
    assert _resnap(old, new, 3.0, 5.0, video_duration=100) == (3.0, 5.95)
    assert _resnap(old, new, 3.0, 5.0, video_duration=5.5) == (3.0, 5.5)  # capped at the video end
