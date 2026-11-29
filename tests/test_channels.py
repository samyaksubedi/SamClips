"""
tests/test_channels.py — several channels: which one an approved clip goes to (PLAN scaling C).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post
from samclips.services import pipeline
from samclips.services.posting import scheduler

NOW = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Two GTA channels + one podcast channel, each with a 40-day-old TikTok account."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    ids = {}
    with db.session_scope() as s:
        for slug, niche in (("gta-a", "gta"), ("gta-b", "gta"), ("pods", "podcast")):
            ch = Channel(slug=slug, name=slug, niche=niche)
            s.add(ch)
            s.flush()
            acc = Account(channel_id=ch.id, platform="tiktok", handle=f"@{slug}", status="active",
                          created_at=NOW - timedelta(days=40))  # fmt: skip
            s.add(acc)
            s.flush()
            ids[slug] = (ch.id, acc.id)
    yield ids
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _clip(options: dict) -> int:
    """An approved clip of a video with these options."""
    _clip.n = getattr(_clip, "n", 0) + 1
    sid = pipeline.create_source(f"v{_clip.n}.mp4", 1, options)
    with db.session_scope() as s:
        m = Moment(source_id=sid, start_sec=0, end_sec=30)
        s.add(m)
        s.flush()
        c = Clip(moment_id=m.id, status="approved")
        s.add(c)
        s.flush()
        return c.id


def test_niche_picks_the_channel_with_most_room(setup) -> None:  # noqa: ANN001
    """A GTA clip goes to a GTA channel — the one with more free slots today."""
    with db.session_scope() as s:
        acc_a = setup["gta-a"][1]
        for i in range(3):  # gta-a already has 3 posts today
            s.add(Post(clip_id=_clip({}), account_id=acc_a, platform="tiktok", status="scheduled",
                       scheduled_at=NOW + timedelta(minutes=10 * i)))  # fmt: skip
    assert scheduler.pick_channel(_clip({"niche": "gta"}), NOW) == setup["gta-b"][0]


def test_campaign_pin_wins_and_unknown_niche_asks(setup) -> None:  # noqa: ANN001
    """Pinned to the podcast channel → it goes there; a niche no channel has → None (ask the user)."""
    with db.session_scope() as s:
        camp = Campaign(site="contentrewards", key="k", title="x", channel_slugs=["pods"], tags=["gta"])
        s.add(camp)
        s.flush()
        cid = camp.id
    assert scheduler.pick_channel(_clip({"campaign_id": cid, "niche": "gta"}), NOW) == setup["pods"][0]
    assert scheduler.pick_channel(_clip({"niche": "cooking"}), NOW) is None


def test_on_approved_schedules_on_one_channel_only(setup) -> None:  # noqa: ANN001
    """Several channels but a niche match → scheduled by itself, on ONE channel (never spread)."""
    posts = scheduler.on_approved(_clip({"niche": "podcast"}))
    assert posts and {p.account_id for p in posts} == {setup["pods"][1]}
    assert scheduler.on_approved(_clip({})) is None  # no niche → ask which channel
