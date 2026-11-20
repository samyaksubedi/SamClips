"""
tests/test_indexer.py — Viral Indexer scoring and aggregation (no network, no Claude).
"""

from datetime import UTC, datetime, timedelta

from samclips.services.indexer.analyze import Fingerprint
from samclips.services.indexer.collect import Candidate, pick_for_details, score, select_groups
from samclips.services.indexer.learn import aggregate


def _c(i: int, channel: str, views: int, days_ago: int = 10, duration: float = 30, title: str = "clip") -> Candidate:
    """A fake candidate uploaded `days_ago` days ago."""
    date = (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y%m%d")
    return Candidate(str(i), "u", title, channel, channel, duration, views, date)


def test_viral_score_is_relative_to_channel() -> None:
    """A small channel's 10x hit outranks a big channel's average video."""
    big = [_c(i, "big", 1_000_000) for i in range(5)]
    small = [_c(10 + i, "small", 10_000) for i in range(4)] + [_c(99, "small", 100_000)]
    scored = score(big + small, max_age_days=60)
    assert scored[0].id == "99" and scored[0].viral_score >= 9


def test_old_long_and_trailer_videos_are_dropped() -> None:
    """Outside the date window, longer than a Short, or official trailers → not used."""
    items = [_c(1, "a", 100, days_ago=200), _c(2, "a", 100, duration=600), _c(3, "a", 100, title="Official Trailer")]
    assert score(items, max_age_days=60) == []


def test_groups_split_viral_and_normal() -> None:
    """Viral = ≥2x their channel; normal = around 1x."""
    items = [_c(i, "ch", 10_000) for i in range(6)] + [_c(50, "ch", 80_000)]
    viral, normal = select_groups(score(items, 60), viral_n=5, normal_n=3)
    assert [c.id for c in viral] == ["50"] and len(normal) == 3 and all(c.group == "normal" for c in normal)


def test_pick_for_details_keeps_recent_first_order() -> None:
    """Only `max_details` lookups, in listing order (Shorts tab = newest first), not by views."""
    entries = [(f"v{i}", (100 - i) * 1000 if i % 2 else 10) for i in range(100)]
    picked = pick_for_details(entries, max_details=10)
    assert picked == [f"v{i}" for i in range(10)]


def test_interleave_mixes_creator_and_fan_clips() -> None:
    """Lookups alternate between the creator's Shorts tab and search results (fan channels)."""
    from samclips.services.indexer.collect import interleave

    tab = [("t0", 1), ("t1", 1), ("t2", 1)]
    search = [("s0", 1)]
    assert [vid for vid, _ in interleave([tab, search])] == ["t0", "s0", "t1", "t2"]


def test_aggregate_compares_groups() -> None:
    """Medians and percentages are computed per group."""
    fps = [
        Fingerprint("1", "viral", "t", 5, duration=20, visual={"has_captions": True, "caption_position": "center"}),
        Fingerprint("2", "viral", "t", 4, duration=24, visual={"has_captions": True, "caption_position": "center"}),
        Fingerprint("3", "normal", "t", 1, duration=50, visual={"has_captions": False}),
    ]
    stats = aggregate(fps)
    assert stats["viral"]["median_duration_sec"] == 22 and stats["viral"]["pct_with_captions"] == 100
    assert stats["normal"]["pct_with_captions"] == 0 and stats["viral"]["caption_positions"][0][0] == "center"
