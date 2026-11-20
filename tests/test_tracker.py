"""
tests/test_tracker.py — Tracker (PLAN 6h): when posts are read, saving readings, views gained,
estimated earnings, learning notes, daily summary, Stats API helpers (throw-away DB, no network).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.api.routes.stats import daily_gains
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post, PostStat, Submission
from samclips.services import pipeline
from samclips.services.tracker import earnings, learning, service, stats, summary
from samclips.services.tracker.stats import Numbers

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Temp DB: one channel/account, a CPM campaign, and 6 posted clips with different views."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    sid = pipeline.create_source("v.mp4", 1, {})
    with db.session_scope() as s:
        ch = Channel(slug="gta", name="GTA")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="youtube", handle="@y", status="active")
        camp = Campaign(site="contentrewards", key="cr:1", title="Speed GTA", pay_model="cpm", rate_per_1k=2.0,
                        brief={"max_pay_per_clip": 50, "min_views_per_clip": 1000})  # fmt: skip
        s.add_all([acc, camp])
        s.flush()
        posts = []
        for i, views in enumerate([100_000, 40_000, 9_000, 3_000, 500, 50_000]):
            m = Moment(source_id=sid, start_sec=i * 60, end_sec=i * 60 + 30, hook=f"hook {i}")
            s.add(m)
            s.flush()
            c = Clip(moment_id=m.id, status="approved", duration_sec=30)
            s.add(c)
            s.flush()
            p = Post(clip_id=c.id, account_id=acc.id, platform="youtube", status="posted",
                     scheduled_at=NOW - timedelta(days=3), posted_at=NOW - timedelta(days=3),
                     post_url=f"https://youtube.com/shorts/abcdefghij{i}", views=views,
                     campaign_id=camp.id if i < 5 else None)  # fmt: skip
            s.add(p)
            s.flush()
            posts.append(p.id)
        # The campaign rejected post 1 (40K views → pays nothing)
        s.add(Submission(post_id=posts[1], campaign_id=camp.id, status="submitted", review_status="rejected"))
    yield {"posts": posts}
    db.get_engine().dispose()
    config.get_settings.cache_clear()


# ---------------------------------------------------------------- schedule


def test_interval_by_age() -> None:
    """Fresh posts are read often, old ones daily, very old ones never."""
    assert service.interval_for(timedelta(hours=1)) == timedelta(minutes=30)
    assert service.interval_for(timedelta(days=2)) == timedelta(hours=3)
    assert service.interval_for(timedelta(days=20)) == timedelta(days=1)
    assert service.interval_for(timedelta(days=40)) is None


def test_is_due() -> None:
    """Never read → due; read 10 min ago at 1 h old → not due; 40 min ago → due."""
    posted = NOW - timedelta(hours=1)
    assert service.is_due(posted, None, NOW)
    assert not service.is_due(posted, NOW - timedelta(minutes=10), NOW)
    assert service.is_due(posted, NOW - timedelta(minutes=40), NOW)
    assert not service.is_due(None, None, NOW)  # not posted
    assert not service.is_due(NOW - timedelta(days=60), None, NOW)  # too old


def test_track_post_saves_reading(setup, monkeypatch) -> None:  # noqa: ANN001
    """A reading updates the post and adds a history row; a failure keeps the old numbers."""
    pid = setup["posts"][0]
    monkeypatch.setattr(stats, "fetch", lambda *a, **k: Numbers(views=123_456, likes=900, comments=12))
    assert service.track_post(pid)
    with db.session_scope() as s:
        post = s.get(Post, pid)
        assert (post.views, post.likes, post.comments) == (123_456, 900, 12)
        assert post.stats_at is not None and post.stats_error is None
        assert len(s.query(PostStat).filter_by(post_id=pid).all()) == 1

    def boom(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise stats.StatsError("page didn't show a view count")

    monkeypatch.setattr(stats, "fetch", boom)
    assert not service.track_post(pid)
    with db.session_scope() as s:
        post = s.get(Post, pid)
        assert post.views == 123_456 and "view count" in post.stats_error


def test_views_gained_from_history(setup) -> None:  # noqa: ANN001
    """Gain = latest reading − last reading before the window (0 for posts newer than it)."""
    p0, p1 = setup["posts"][:2]
    with db.session_scope() as s:
        s.add_all([
            PostStat(post_id=p0, views=1000, taken_at=NOW - timedelta(hours=30)),
            PostStat(post_id=p0, views=5000, taken_at=NOW - timedelta(hours=2)),
            PostStat(post_id=p1, views=700, taken_at=NOW - timedelta(hours=5)),
        ])  # fmt: skip
    assert service.views_gained(NOW - timedelta(hours=24), NOW) == 4000 + 700


def test_youtube_id() -> None:
    """Video ids are found in every YouTube link form."""
    assert stats.youtube_id("https://youtube.com/shorts/abcdefghijk") == "abcdefghijk"
    assert stats.youtube_id("https://www.youtube.com/watch?v=abcdefghijk&t=3") == "abcdefghijk"
    assert stats.youtube_id("https://youtu.be/abcdefghijk") == "abcdefghijk"
    assert stats.youtube_id("https://instagram.com/reel/x") is None


# ---------------------------------------------------------------- earnings


def test_estimate_post_rules() -> None:
    """Rate × views − fee, capped, nothing under the minimum or when rejected."""
    assert earnings.estimate_post(10_000, 2.0, 0.10, None, False) == 18.0
    assert earnings.estimate_post(100_000, 2.0, 0.10, {"max_pay_per_clip": 50}, False) == 50.0
    assert earnings.estimate_post(500, 2.0, 0.0, {"min_views_per_clip": 1000}, False) == 0.0
    assert earnings.estimate_post(10_000, 2.0, 0.0, None, True) == 0.0
    assert earnings.estimate_post(10_000, None, 0.0, None, False) == 0.0


def test_summary_and_payouts(setup) -> None:  # noqa: ANN001
    """Campaign posts: 100K (cap $50) + 40K (rejected) + 9K ($16.20) + 3K ($5.40) + 500 (< min) = $71.60."""
    sm = earnings.summary()
    assert sm.estimated_usd == pytest.approx(71.60)
    assert sm.campaigns[0].posts == 5 and sm.paid_usd == 0
    earnings.add_payout("contentrewards", 25.5, "first payout")
    assert earnings.summary().paid_usd == 25.5


# ---------------------------------------------------------------- learning loop


def test_performance_notes_best_and_worst(setup) -> None:  # noqa: ANN001
    """Top hooks (most views) and flops (fewest) go into the prompt text."""
    notes = learning.performance_notes(None)
    assert notes is not None
    top_line = next(line for line in notes.splitlines() if line.startswith("- TOP"))
    assert "hook 0" in top_line and "100,000" in top_line
    assert any(line.startswith("- FLOP") and "hook 4" in line for line in notes.splitlines())


def test_insights_shape(setup) -> None:  # noqa: ANN001
    """Stats page insights: approval rate + averages by platform."""
    ins = learning.insights()
    assert ins["approval_rate"] == 1.0
    assert ins["by_platform"][0]["name"] == "youtube" and ins["by_platform"][0]["posts"] == 6
    assert ins["judged_posts"] == 6


def test_playbook_includes_performance_notes(setup) -> None:  # noqa: ANN001
    """The moment-finding playbook gets the 'our own posts' section once there is data."""
    with db.session_scope() as s:
        source_id = s.query(Moment).first().source_id
    text = pipeline._playbook_for(source_id)
    assert text and "OUR OWN POSTS" in text


# ---------------------------------------------------------------- daily summary


def test_summary_due_once_per_day() -> None:
    """Sent at/after the hour, once per local day; -1 = off."""
    evening = datetime(2026, 11, 21, 21, 5)
    assert summary.is_due(evening, 21, None)
    assert not summary.is_due(evening, 21, "2026-11-21")
    assert summary.is_due(evening, 21, "2026-11-20")
    assert not summary.is_due(datetime(2026, 11, 21, 20, 59), 21, None)
    assert not summary.is_due(evening, -1, None)


def test_summary_text(setup) -> None:  # noqa: ANN001
    """The message has the main lines (and is valid for Telegram's HTML)."""
    text = summary.build_text(summary.day_numbers())
    assert "Daily summary" in text and "views today" in text and "earned so far" in text


# ---------------------------------------------------------------- Stats API helper


def test_daily_gains_per_day() -> None:
    """First reading counts all its views; later readings count their growth; empty days are 0."""
    today = datetime(2026, 11, 21, 12, 0, tzinfo=UTC).astimezone()
    d1 = (today - timedelta(days=1)).astimezone(UTC)
    readings = [(1, 100, d1), (1, 250, today.astimezone(UTC)), (2, 40, today.astimezone(UTC))]
    out = daily_gains(readings, 3, today)
    assert [d["views"] for d in out] == [0, 100, 150 + 40]
