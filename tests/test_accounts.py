"""
tests/test_accounts.py — one shared queue + a counter per account (posting/accounts.py, PLAN J).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post
from samclips.services import pipeline
from samclips.services.notify import commands
from samclips.services.posting import accounts, scheduler

NOW = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)  # 8 am New York → inside a Tier-1 window


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Channel with one warming TikTok account (2/day) and approved clips from an AI and a Studio video."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    ai_src = pipeline.create_source("ai.mp4", 1, {})
    studio_src = pipeline.create_source("studio.mp4", 1, {"origin": "studio"})
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C", audience="tier1")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="tiktok", handle="@c", status="warming", created_at=NOW)
        s.add(acc)
        s.flush()
        clips = []
        for sid, start in ((ai_src, 0), (ai_src, 300), (studio_src, 0), (ai_src, 600)):
            m = Moment(source_id=sid, start_sec=start, end_sec=start + 30, hook="h")
            s.add(m)
            s.flush()
            c = Clip(moment_id=m.id, status="approved")
            s.add(c)
            s.flush()
            clips.append(c.id)
        ids = {"channel": ch.id, "account": acc.id, "clips": clips, "ai_src": ai_src}
    yield ids
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_origin_of_options() -> None:
    """Studio / Telegram set their origin; live cuts are 'live'; anything else is AI."""
    assert accounts.origin_of({"origin": "studio"}) == "studio"
    assert accounts.origin_of({"live": True}) == "live"
    assert accounts.origin_of({}) == "ai"


def test_ai_and_manual_share_one_counter_and_full_day_is_told(setup, monkeypatch) -> None:  # noqa: ANN001
    """AI + Studio posts fill the same 2 warming slots; the 3rd goes to the next day with one message."""
    sent: list[tuple[str, str | None]] = []
    monkeypatch.setattr("samclips.services.notify.telegram.notify",
                        lambda text, key=None, **_: sent.append((text, key)) or True)
    c_ai, _c_ai2, c_studio, c_ai3 = setup["clips"]
    scheduler.schedule_clip(c_ai, setup["channel"], now=NOW)
    studio_posts = scheduler.schedule_clip(c_studio, setup["channel"], now=NOW)
    assert studio_posts[0].origin == "studio"
    with db.session_scope() as s:
        acc = s.get(Account, setup["account"])
        t = accounts.today(acc, s.get(Channel, acc.channel_id), s, NOW)
    assert (t.used, t.limit, t.ai, t.manual) == (2, 2, 1, 1)
    assert not sent  # still room → no message
    third = scheduler.schedule_clip(c_ai3, setup["channel"], now=NOW)[0]
    assert third.status == "scheduled"
    assert len(sent) == 1 and "full today (2/2)" in sent[0][0]
    assert "1 AI · 1 manual" in sent[0][0] and sent[0][1].startswith("full:")  # once-per-day key


def test_deadline_warning_when_the_next_slot_is_too_late(setup, monkeypatch) -> None:  # noqa: ANN001
    """A campaign ending today + a full day → the message says it's past the deadline."""
    sent: list[str] = []
    monkeypatch.setattr("samclips.services.notify.telegram.notify",
                        lambda text, key=None, **_: sent.append(text) or True)
    with db.session_scope() as s:
        camp = Campaign(site="contentrewards", key="k", title="x", brief={"deadline": NOW.date().isoformat()})
        s.add(camp)
        s.flush()
        cid = camp.id
    pipeline.save_options(setup["ai_src"], {"campaign_id": cid})
    for c in setup["clips"][:2]:
        scheduler.schedule_clip(c, setup["channel"], now=NOW)
    scheduler.schedule_clip(setup["clips"][3], setup["channel"], now=NOW)
    assert sent and "after the campaign deadline" in sent[-1]


def test_overview_and_telegram_accounts(setup) -> None:  # noqa: ANN001
    """The Accounts overview carries the counter / pace / queue; /accounts renders it."""
    scheduler.schedule_clip(setup["clips"][0], setup["channel"], now=NOW)
    with db.session_scope() as s:
        # A post from yesterday with views (last post + health have something to show)
        s.add(Post(clip_id=setup["clips"][1], account_id=setup["account"], platform="tiktok", status="posted",
                   scheduled_at=NOW - timedelta(days=2), posted_at=NOW - timedelta(days=2), views=120,
                   post_url="https://tiktok.com/@c/video/1"))  # fmt: skip
    rows = accounts.overview(NOW)
    assert len(rows) == 1
    a = rows[0]
    assert a["tier"] == "warming" and a["per_day"] == 2 and a["gap_min"] == 240
    assert a["today"]["used"] == 1 and a["last_post"]["url"].endswith("/1")
    assert sum(d["scheduled"] for d in a["upcoming"]) == 1
    reply = commands.COMMANDS["accounts"]()
    assert "Tiktok @c" in reply.text and "Today" in reply.text
