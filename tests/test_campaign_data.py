"""
tests/test_campaign_data.py — Content Rewards' own data, crowding in the fit score, sort orders,
/campaigns sort buttons (throw-away DB, no browser / Claude).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Campaign
from samclips.services.scout import cr_api, extract
from samclips.services.scout import service as scout
from samclips.services.scout.sites import BY_KEY

KITSCH = {
    "id": "2f4e4a26-0643-449f-80da-db22d0755d21", "name": "Kitsch x Nic Vans", "organizationName": "Clip Farm",
    "description": "Kitsch makes hair care.\nNic dresses as Santa.", "payoutType": "cpm", "cpmMaxRateCents": 150,
    "budgetCents": 4000000, "metrics": {"budgetSpentCents": 45405, "creatorCount": 16},
    "platforms": ["instagram", "tiktok", "youtube"], "launchDate": "2026-11-19T03:19:28.000Z",
    "banner": "org/campaigns/thumbnails/x.webp", "requiresApplication": False,
}  # fmt: skip


def test_content_rewards_fields_are_exact() -> None:
    f = cr_api.fields(KITSCH)
    assert (f["rate_per_1k"], f["budget_usd"], f["spent_usd"], f["clippers"]) == (1.5, 40000.0, 454.05, 16)
    assert f["platforms"] == ["Instagram", "TikTok", "YouTube"] and f["organizer"] == "Clip Farm"
    assert f["url"].endswith(KITSCH["id"]) and f["image_url"].startswith(cr_api.CDN)
    assert f["launched_at"].year == 2026 and f["status"] == "open"
    line = cr_api.line(KITSCH)
    assert "\n" not in line and "clippers: 16" in line and "$1.5/1K" in line


def test_pool_fields_and_nested_answers() -> None:
    pool = {**KITSCH, "id": "p1", "name": "LACY Pool", "payoutType": "pool", "budgetCents": 1250000,
            "metrics": {"creatorCount": 1267}}  # fmt: skip
    found = cr_api.campaigns_in({"data": {"campaigns": [pool, {"group": {"campaigns": [KITSCH]}}]}})
    assert [x["name"] for x in found] == ["LACY Pool", "Kitsch x Nic Vans"]
    f = cr_api.fields(pool)
    assert f["pool_usd"] == 12500.0 and f["budget_usd"] is None and f["rate_per_1k"] is None


def _c(**kw) -> dict:  # noqa: ANN003
    return {"title": "GTA 6 clips", "kind": "clipping", "tags": ["gta 6"], "status": "open", **kw}


def test_crowded_pool_scores_lower() -> None:
    """Same $10K pool: 7 clippers ≫ 832 ≫ 3,094."""
    cr, niches = BY_KEY["contentrewards"], "gta 6"
    quiet, _ = extract.score(_c(pay_model="pool", pool_usd=10000, clippers=7), cr, niches)
    mid, why = extract.score(_c(pay_model="pool", pool_usd=10000, clippers=832), cr, niches)
    crowded, _ = extract.score(_c(pay_model="pool", pool_usd=10000, clippers=3094), cr, niches)
    assert quiet > mid > crowded and "832 clippers" in why


def test_cant_do_rules_and_launch_date() -> None:
    cr, niches = BY_KEY["contentrewards"], "gta 6"
    ok, _ = extract.score(_c(rate_per_1k=2), cr, niches)
    blocked, why = extract.score(_c(rate_per_1k=2, blockers=1), cr, niches)
    assert blocked == pytest.approx(ok * 0.7, abs=0.2) and "can't do" in why
    new, _ = extract.score(_c(rate_per_1k=2, launched_at=datetime.now(UTC) - timedelta(days=1)), cr, niches)
    old, _ = extract.score(_c(rate_per_1k=2, launched_at=datetime.now(UTC) - timedelta(days=9)), cr, niches)
    assert new - old == 10


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_sort_orders(temp_db) -> None:  # noqa: ANN001
    now = datetime.now(UTC)
    with db.session_scope() as s:
        for key, score, clippers, pool, rate, days in (
            ("a", 90, 832, 10000, None, 5), ("b", 70, 7, 5000, None, 1), ("c", 50, None, None, 3.0, 3),
        ):  # fmt: skip
            s.add(Campaign(site="contentrewards", key=key, title=key, score=score, clippers=clippers,
                           pool_usd=pool, rate_per_1k=rate, launched_at=now - timedelta(days=days)))  # fmt: skip
    order = lambda sort: [c.key for c in scout.top(10, sort=sort)]  # noqa: E731
    assert order("score") == ["a", "b", "c"]
    assert order("new") == ["b", "c", "a"]
    assert order("quiet") == ["b", "a", "c"]  # unknown clippers last
    assert order("crowded") == ["a", "b", "c"]
    assert order("budget") == ["a", "b", "c"]
    assert order("pay") == ["c", "a", "b"]


def test_campaigns_command_has_sort_buttons(temp_db, monkeypatch) -> None:  # noqa: ANN001
    from samclips.services.notify import boards, commands

    monkeypatch.setattr(boards, "campaigns_board", lambda items: None)
    with db.session_scope() as s:
        s.add(Campaign(site="contentrewards", key="k", title="Kai pool", score=90, clippers=832, pool_usd=10000,
                       pay_model="pool", url="https://contentrewards.com/c/campaigns/k"))  # fmt: skip
    reply = commands.cmd_campaigns("quiet")
    data = [b["callback_data"] for row in reply.buttons for b in row if "callback_data" in b]
    assert "cs:new" in data and "cs:quiet" in data
    assert any(b["text"].startswith("✓ ") for row in reply.buttons for b in row)
    assert "👥 832" in reply.text and "Fewest clippers" in reply.text
