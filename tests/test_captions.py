"""
tests/test_captions.py — ASS caption building (render/captions.py).
"""

from samclips.services.render.captions import ass_color, ass_time, build_ass, group_words
from samclips.services.styles.schemas import CaptionStyle, HookStyle
from samclips.services.transcribe.schemas import Word


def test_ass_color_is_bgr() -> None:
    """ASS stores colours as &HAABBGGRR, so yellow #FFE600 becomes &H0000E6FF."""
    assert ass_color("#FFE600") == "&H0000E6FF"
    assert ass_color("#000000", 128) == "&H80000000"


def test_censor_masks_swears_keeps_punctuation() -> None:
    """Swear words are masked in captions; normal words untouched."""
    from samclips.services.render.captions import censor

    assert censor("fuck?") == "f**k?"
    assert censor("Fucking") == "F**king"
    assert censor("tigers") == "tigers"


def test_ass_time_format() -> None:
    """Seconds convert to H:MM:SS.cc."""
    assert ass_time(0) == "0:00:00.00"
    assert ass_time(65.37) == "0:01:05.37"


def test_group_words_splits_on_size_and_sentence_end() -> None:
    """Groups hold at most max_words and break after a full stop."""
    words = [Word(text=t, start=i * 0.3, end=i * 0.3 + 0.25) for i, t in enumerate(["a", "b.", "c", "d", "e", "f"])]
    groups = group_words(words, max_words=3)
    assert [[w.text for w in g] for g in groups] == [["a", "b."], ["c", "d", "e"], ["f"]]


def test_caption_groups_never_overlap() -> None:
    """The last word of a group must end before the next group starts (bug seen in first real clip)."""
    words = [
        Word(text="every", start=0.0, end=0.3),
        Word(text="time.", start=0.3, end=0.6),  # sentence end → new group after this
        Word(text="this", start=0.65, end=0.9),  # starts only 0.05s later
    ]
    text = build_ass(words, CaptionStyle(), HookStyle(show=False), "", duration=2.0)
    lines = [ln for ln in text.splitlines() if ",Caption," in ln]
    # Event 2 ("time." highlighted) must end no later than event 3 ("this") starts
    assert lines[1].split(",")[2] <= lines[2].split(",")[1]


def test_build_ass_contains_hook_and_one_event_per_word() -> None:
    """The file has a Hook line and one Caption line per spoken word."""
    words = [Word(text="hi", start=0.0, end=0.3), Word(text="there", start=0.35, end=0.7)]
    text = build_ass(words, CaptionStyle(), HookStyle(), "Watch this", duration=5.0)
    assert "Watch this" in text
    assert text.count(",Caption,") == 2
    assert text.count(",Hook,") == 1
