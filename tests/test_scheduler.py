"""
tests/test_scheduler.py — approve → scheduled posts, posting limits, duplicate guard (throw-away DB).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Moment
from samclips.services import pipeline
from samclips.services.posting import scheduler


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Temp DB with channel 'GTA' (TikTok + YouTube accounts) and a video with 3 approved clips."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    sid = pipeline.create_source("v.mp4", 1, {})
    with db.session_scope() as s:
        ch = Channel(slug="gta", name="GTA 6 Moments", posts_per_day=4, min_gap_min=90, window_start=0, window_end=24)
        s.add(ch)
        s.flush()
        # Accounts added 20 days before NOW → "normal" tier (5/day, ≥ 2 h), not warming
        old = NOW - timedelta(days=20)
        s.add_all([
            Account(channel_id=ch.id, platform="tiktok", handle="@t", status="active", created_at=old),
            Account(channel_id=ch.id, platform="youtube", handle="@y", status="active", created_at=old),
        ])
        clips = []
        for a, b in ((0, 30), (5, 32), (100, 130)):  # clip 2 overlaps clip 1 (same moment)
            m = Moment(source_id=sid, start_sec=a, end_sec=b, caption="Speed loses it", hashtags=["gta6"])
            s.add(m)
            s.flush()
            c = Clip(moment_id=m.id, status="approved")
            s.add(c)
            s.flush()
            clips.append(c.id)
        channel_id = ch.id
    yield {"source": sid, "channel": channel_id, "clips": clips}
    db.get_engine().dispose()
    config.get_settings.cache_clear()


NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def test_one_post_per_account_with_caption(setup) -> None:  # noqa: ANN001
    """Approved clip → a scheduled post on TikTok and on YouTube, caption + hashtags included."""
    posts = scheduler.schedule_clip(setup["clips"][0], setup["channel"], now=NOW)
    assert sorted(p.platform for p in posts) == ["tiktok", "youtube"]
    assert all(p.status == "scheduled" and p.scheduled_at > NOW for p in posts)
    assert posts[0].caption == "Speed loses it\n\n#gta6"


def test_same_clip_or_same_moment_is_blocked(setup) -> None:  # noqa: ANN001
    """Posting the clip again, or another clip of the same moment, is blocked per platform."""
    scheduler.schedule_clip(setup["clips"][0], setup["channel"], now=NOW)
    again = scheduler.schedule_clip(setup["clips"][0], setup["channel"], now=NOW)
    assert {p.status for p in again} == {"blocked"} and "already on" in again[0].error
    overlap = scheduler.schedule_clip(setup["clips"][1], setup["channel"], now=NOW)
    assert {p.status for p in overlap} == {"blocked"} and "same moment" in overlap[0].error


def test_posts_on_one_account_keep_their_gap(setup) -> None:  # noqa: ANN001
    """Two different clips on the same account are at least min_gap_min (90 min) apart."""
    first = scheduler.schedule_clip(setup["clips"][0], setup["channel"], now=NOW)
    second = scheduler.schedule_clip(setup["clips"][2], setup["channel"], now=NOW)
    t1 = next(p.scheduled_at for p in first if p.platform == "tiktok")
    t2 = next(p.scheduled_at for p in second if p.platform == "tiktok")
    assert abs(t2 - t1) >= timedelta(minutes=90)


def test_unapproved_clip_is_blocked(setup) -> None:  # noqa: ANN001
    """Only approved clips are posted."""
    with db.session_scope() as s:
        s.get(Clip, setup["clips"][2]).status = "pending_review"
    posts = scheduler.schedule_clip(setup["clips"][2], setup["channel"], now=NOW)
    assert {p.status for p in posts} == {"blocked"}


def test_campaign_platforms_limit_the_accounts(setup) -> None:  # noqa: ANN001
    """A campaign that only allows TikTok → no YouTube post."""
    with db.session_scope() as s:
        camp = Campaign(site="contentrewards", key="k", title="x", brief={"platforms": ["TikTok"]})
        s.add(camp)
        s.flush()
        cid = camp.id
    pipeline.save_options(setup["source"], {"campaign_id": cid})
    posts = scheduler.schedule_clip(setup["clips"][2], setup["channel"], now=NOW)
    assert [p.platform for p in posts] == ["tiktok"] and posts[0].campaign_id == cid


def test_warming_accounts_post_at_most_two_a_day(setup) -> None:  # noqa: ANN001
    """New (warming) accounts: the 3rd clip of the day moves to the next day."""
    with db.session_scope() as s:
        for acc in s.query(Account).all():
            acc.status = "warming"
        # Two more approved clips far apart in the video (no same-moment blocking)
        sid = setup["source"]
        extra = []
        for a in (300, 600):
            m = Moment(source_id=sid, start_sec=a, end_sec=a + 30)
            s.add(m)
            s.flush()
            c = Clip(moment_id=m.id, status="approved")
            s.add(c)
            s.flush()
            extra.append(c.id)
    days = set()
    for cid in [setup["clips"][0], setup["clips"][2], *extra]:
        tt = next(p for p in scheduler.schedule_clip(cid, setup["channel"], now=NOW) if p.platform == "tiktok")
        days.add(tt.scheduled_at.astimezone().date())
    assert len(days) >= 2  # 4 clips at 2/day → at least 2 different days


def test_us_audience_posts_land_in_us_eastern_windows(setup) -> None:  # noqa: ANN001
    """Audience 'us' → every post inside 7–10 / 12–14 / 18–23 New York time, whatever the laptop's zone."""
    from zoneinfo import ZoneInfo

    with db.session_scope() as s:
        s.get(Channel, setup["channel"]).audience = "us"
    times = []
    for cid in (setup["clips"][0], setup["clips"][2]):
        times += [
            p.scheduled_at for p in scheduler.schedule_clip(cid, setup["channel"], now=NOW) if p.status == "scheduled"
        ]
    assert times
    for t in times:
        ny = t.astimezone(ZoneInfo("America/New_York"))
        h = ny.hour + ny.minute / 60
        assert 7 <= h < 10 or 12 <= h < 14 or 18 <= h < 23, ny


def test_tier1_windows_cover_uk_and_australia_evenings() -> None:
    """The Tier-1 preset also posts in UK and Sydney evenings (not only US hours)."""
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo

    from samclips.services.posting import audiences

    w = audiences.windows_for("tier1")
    uk_evening = dt(2026, 11, 21, 20, 0, tzinfo=ZoneInfo("Europe/London"))  # 3 pm New York: no US window
    syd_evening = dt(2026, 11, 22, 19, 30, tzinfo=ZoneInfo("Australia/Sydney"))
    us_night = dt(2026, 11, 21, 3, 0, tzinfo=ZoneInfo("America/New_York"))  # 8 am London, 7 pm Sydney
    assert audiences.in_window(uk_evening, w) and audiences.in_window(syd_evening, w)
    assert audiences.in_window(us_night, w)  # Sydney evening → still a Tier-1 slot
    assert not audiences.in_window(us_night, audiences.windows_for("us"))


def test_fast_channel_setting_is_capped_by_the_safe_pace(setup) -> None:  # noqa: ANN001
    """
    The setting that got the accounts banned (500/day, 10 min, around the clock) is overridden:
    a proven account still posts ≥ 90 min apart (+ random 0–5 min), at most 8 a day.
    """
    from collections import Counter
    from datetime import UTC, datetime

    from samclips.core import db
    from samclips.core.models import Account, Channel, Clip, Moment, Post, Source
    from samclips.services.posting import audiences, limits, scheduler

    now = datetime(2026, 11, 22, 3, 0, tzinfo=UTC)
    with db.session_scope() as s:
        src = Source(url="u", kind="local")
        s.add(src)
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30, hook="h", score=50)
        s.add(m)
        s.flush()
        clip = Clip(moment_id=m.id, status="approved", file_path="x.mp4")
        s.add(clip)
        s.flush()
        ch = s.query(Channel).first()
        ch.min_gap_min, ch.posts_per_day, ch.audience = 10, 500, "always"
        acc = s.query(Account).filter(Account.platform == "tiktok").one()
        acc.created_at = now - timedelta(days=60)  # proven: the fastest safe tier
        times = []
        for _ in range(20):
            t = scheduler._next_slot(s, acc, ch, now)
            s.add(Post(clip_id=clip.id, account_id=acc.id, platform="tiktok", status="scheduled", scheduled_at=t))
            s.flush()
            times.append(t)
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(sorted(times), sorted(times)[1:], strict=False)]
    assert all(g >= limits.TIERS["proven"][1] for g in gaps), gaps
    assert len({round(g) for g in gaps}) > 1  # random, not a fixed beat
    w = audiences.windows_for("always")  # removed preset → Tier-1 waking hours
    assert w == audiences.windows_for("tier1")
    per_day = Counter(audiences.day_key(t, w) for t in times)
    assert max(per_day.values()) <= limits.TIERS["proven"][0]


def test_blocked_account_gets_no_posts_before_its_block_ends(setup) -> None:  # noqa: ANN001
    """YouTube's daily upload limit → that account's next slot is after blocked_until (others unaffected)."""
    from datetime import UTC, datetime, timedelta

    from samclips.core import db
    from samclips.core.models import Account, Channel
    from samclips.services.posting import scheduler

    now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
    with db.session_scope() as s:
        ch = s.query(Channel).first()
        ch.min_gap_min, ch.posts_per_day, ch.audience = 10, 500, "always"
        yt = s.query(Account).filter(Account.platform == "youtube").one()
        tt = s.query(Account).filter(Account.platform == "tiktok").one()
        yt.blocked_until = now + timedelta(hours=24)
        assert scheduler._next_slot(s, yt, ch, now) >= now + timedelta(hours=24)
        assert scheduler._next_slot(s, tt, ch, now) < now + timedelta(hours=1)
