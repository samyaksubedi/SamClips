"""
tests/test_limits.py — safe posting pace, auto-brake, shadow-ban check, weekly raise (posting/limits.py).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Channel, Clip, Moment, Post, Source
from samclips.services.posting import limits

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def acc(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Temp DB with one channel set to the old ban-causing pace and one 60-day-old TikTok account."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C", posts_per_day=500, min_gap_min=10, audience="tier1")
        s.add(ch)
        s.flush()
        a = Account(channel_id=ch.id, platform="tiktok", handle="@c", status="active",
                    created_at=NOW - timedelta(days=60))  # fmt: skip
        s.add(a)
        s.flush()
        aid = a.id
    yield aid
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _pace(aid: int, now: datetime = NOW) -> limits.Pace:
    """Pace of an account, read fresh from the DB."""
    with db.session_scope() as s:
        a = s.get(Account, aid)
        return limits.pace(a, s.get(Channel, a.channel_id), now)


def test_tiers_by_age_and_hard_ceiling(acc) -> None:  # noqa: ANN001
    """500/day · 10 min never gets through: proven 8 · 90, normal 5 · 120, warming 2 · 240."""
    assert _pace(acc) == limits.Pace(per_day=8, gap_min=90, tier="proven")
    assert _pace(acc, NOW - timedelta(days=40)) == limits.Pace(per_day=5, gap_min=120, tier="normal")
    assert _pace(acc, NOW - timedelta(days=50)).tier == "warming"  # 10 days old then
    with db.session_scope() as s:
        s.get(Account, acc).status = "warming"  # set by hand → warming whatever the age
    assert _pace(acc) == limits.Pace(per_day=2, gap_min=240, tier="warming")


def test_channel_setting_can_only_slow_down(acc) -> None:  # noqa: ANN001
    """A slower channel setting wins (3/day, 3 h); it can't exceed the tier."""
    with db.session_scope() as s:
        ch = s.query(Channel).one()
        ch.posts_per_day, ch.min_gap_min = 3, 180
    assert _pace(acc) == limits.Pace(per_day=3, gap_min=180, tier="proven")


def test_block_errors_are_recognised() -> None:
    """Platform push-back vs ordinary failures."""
    assert limits.is_block_error("Action Blocked: try again later to protect our community")
    assert limits.is_block_error("Too many requests (429)")
    assert limits.is_block_error("Your account is temporarily restricted")
    assert not limits.is_block_error("the clip's video file is missing")
    assert not limits.is_block_error("Timeout 30000ms exceeded waiting for selector")
    assert not limits.is_block_error(None)


def test_brake_pauses_48h_halves_once_and_tells_once(acc, monkeypatch) -> None:  # noqa: ANN001
    """First sign → 48 h pause + limit 8 → 4 + one message; a second sign during the brake changes nothing."""
    sent = []
    monkeypatch.setattr(limits, "_tell_brake", lambda *a: sent.append(a))
    assert limits.brake(acc, "Action blocked", NOW) is True
    p = _pace(acc, NOW)
    assert p.per_day == 4 and p.braked
    with db.session_scope() as s:
        a = s.get(Account, acc)
        assert limits.not_before(a) == NOW + timedelta(hours=48)
        assert a.brake_reason == "Action blocked"
    assert limits.brake(acc, "again", NOW + timedelta(hours=1)) is False
    assert _pace(acc, NOW).per_day == 4 and len(sent) == 1


def test_scheduler_waits_for_the_brake(acc, monkeypatch) -> None:  # noqa: ANN001
    """No slot before braked_until."""
    from samclips.services.posting import scheduler

    monkeypatch.setattr(limits, "_tell_brake", lambda *a: None)
    limits.brake(acc, "Action blocked", NOW)
    with db.session_scope() as s:
        a = s.get(Account, acc)
        assert scheduler._next_slot(s, a, s.get(Channel, a.channel_id), NOW) >= NOW + timedelta(hours=48)


def test_limit_grows_back_one_per_healthy_week(acc, monkeypatch) -> None:  # noqa: ANN001
    """4 → 5 after a week, … → back to the tier (cap dropped); nothing during the brake itself."""
    monkeypatch.setattr(limits, "_tell_brake", lambda *a: None)
    limits.brake(acc, "Action blocked", NOW)
    assert limits.raise_caps(NOW + timedelta(days=1)) == 0  # still braked
    t = NOW
    caps = []
    for _ in range(6):
        t += timedelta(days=7)
        limits.raise_caps(t)
        with db.session_scope() as s:
            caps.append(s.get(Account, acc).daily_cap)
    # Proven account (8/day) braked to 4 → 5, 6, 7, then back at 8 = the extra limit is dropped
    assert caps == [5, 6, 7, None, None, None]


def test_reach_check_spots_a_shadow_ban() -> None:
    """Newest 5 near zero while older posts did fine = dead; a slow new account is not."""
    assert limits.reach_looks_dead([3, 0, 12, 5, 8, 900, 1200, 450, 2000])
    assert not limits.reach_looks_dead([3, 0, 12, 5, 8, 15, 30, 9])  # never had reach: not a ban sign
    assert not limits.reach_looks_dead([3, 0, 400, 5, 8, 900, 1200, 450])  # one recent post did fine
    assert not limits.reach_looks_dead([3, 0, 12])  # too little history


def test_check_reach_brakes_from_the_db(acc, monkeypatch) -> None:  # noqa: ANN001
    """Posted posts with dead recent views in the DB → the account gets braked."""
    monkeypatch.setattr(limits, "_tell_brake", lambda *a: None)
    with db.session_scope() as s:
        src = Source(url="u", kind="local")
        s.add(src)
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30)
        s.add(m)
        s.flush()
        c = Clip(moment_id=m.id, status="approved")
        s.add(c)
        s.flush()
        # 9 posts, one a day; the newest 5 got ~nothing
        for i, views in enumerate([2, 0, 5, 1, 9, 800, 1500, 600, 2000]):
            at = NOW - timedelta(days=2 + i)
            s.add(Post(clip_id=c.id, account_id=acc, platform="tiktok", status="posted", scheduled_at=at,
                       posted_at=at, views=views))  # fmt: skip
    assert limits.check_reach(acc, NOW) is True
    assert _pace(acc, NOW).braked
