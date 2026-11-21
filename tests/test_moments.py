"""
tests/test_moments.py — cleaning and fallback logic of the moment finder (no Claude needed).
"""

from samclips.services.moments.service import MomentPick, clean_moments, heuristic_moments, transcript_lines
from samclips.services.transcribe.schemas import Word


def _words(n: int, step: float = 0.5) -> list[Word]:
    """n evenly spaced words: w0 at 0s, w1 at 0.5s, ..."""
    return [Word(text=f"w{i}", start=i * step, end=i * step + 0.4) for i in range(n)]


def test_clean_snaps_to_words_and_drops_overlaps() -> None:
    """Moments snap to word boundaries; the lower-scored overlapping moment is dropped."""
    words = _words(200)  # 100 seconds of speech
    picks = [
        MomentPick(start=10.2, end=30.1, score=90),
        MomentPick(start=20.0, end=40.0, score=50),  # overlaps the first → dropped
        MomentPick(start=50.0, end=70.0, score=70),
    ]
    cleaned = clean_moments(picks, words, min_sec=15, max_sec=60)
    assert [p.score for p in cleaned] == [90, 70]
    assert cleaned[0].start <= 10.0


def test_clean_trims_too_long_moment() -> None:
    """A 90s pick is shortened to fit max_sec."""
    cleaned = clean_moments([MomentPick(start=0, end=95, score=1)], _words(200), min_sec=15, max_sec=60)
    assert cleaned and cleaned[0].duration <= 60.5


def test_transcript_lines_have_timestamps() -> None:
    """Lines start with [seconds] so Claude can reference times."""
    lines = transcript_lines(_words(40))
    assert lines[0].startswith("[0.0] w0")


def test_auto_clip_count_scales_with_length() -> None:
    """1 clip per 6 min, at least 2, at most 25."""
    from samclips.services.moments.service import auto_clip_count

    assert auto_clip_count(8 * 60, 6, 2, 25) == 2  # short video → minimum
    assert auto_clip_count(14 * 60, 6, 2, 25) == 3  # TED talk
    assert auto_clip_count(35 * 60, 6, 2, 25) == 6  # Speed GTA 6 video
    assert auto_clip_count(10 * 3600, 6, 2, 25) == 25  # 10-hour stream → maximum


def test_heuristic_returns_moments() -> None:
    """The no-AI fallback still produces candidates."""
    assert heuristic_moments(_words(200), count=3, target_sec=30)


def test_gemini_picks_get_posting_text(monkeypatch) -> None:  # noqa: ANN001
    """A pick without title/caption/hashtags (Gemini) gets them from one Claude call; others untouched."""
    from samclips.core import claude
    from samclips.services.moments import service
    from samclips.services.moments.service import MomentPick
    from samclips.services.transcribe.schemas import Transcript, Word

    words = [Word(text="steal", start=1, end=2), Word(text="cash", start=2, end=3)]
    tr = Transcript(language="en", duration=60, segments=[], words=words)
    full = MomentPick(start=0, end=30, hook="h1", title="T", caption="C", hashtags=["gta6"], picked_by="claude")
    bare = MomentPick(start=0, end=30, hook="Stealing GTA 6 cash IRL?", picked_by="gemini")
    calls = []

    def fake(prompt, schema, **kw):  # noqa: ANN001, ANN003, ANN202
        calls.append(prompt)
        return {
            "clips": [
                {"id": 1, "title": "MrBeast GTA 6 heist", "caption": "Would you? 💸", "hashtags": ["#GTA6", "mrbeast"]}
            ]
        }

    monkeypatch.setattr(claude, "ask_json", fake)
    assert service.fill_post_text([full, bare], tr, title="Video") == 1
    assert (bare.title, bare.caption, bare.hashtags) == ("MrBeast GTA 6 heist", "Would you? 💸", ["GTA6", "mrbeast"])
    assert full.title == "T" and len(calls) == 1 and "#1 hook: Stealing GTA 6 cash IRL?" in calls[0]
    assert service.fill_post_text([full], tr, title="Video") == 0 and len(calls) == 1  # nothing missing → no call
