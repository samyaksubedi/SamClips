"""
tests/test_scout.py — Campaign Scout scoring + gambling filter (no browser, no Claude).
"""

from samclips.services.scout import extract
from samclips.services.scout.sites import BY_KEY

NICHES = "gta,gta 6,ishowspeed,kai cenat,streamer"
EXCLUDE = "casino,betting,bet,slot,poker,stake"


def _c(**kw) -> dict:  # noqa: ANN003
    """A campaign dict like Claude returns, with sensible defaults."""
    base = {"title": "x", "kind": "clipping", "pay_model": "cpm", "gambling": False, "status": "open"}
    return {**base, **kw}


def test_gta_pool_beats_unrelated_music_campaign() -> None:
    """Our niche + big pool + fresh ranks far above an off-niche music campaign."""
    cr = BY_KEY["contentrewards"]
    gta, _ = extract.score(
        _c(title="Kai Cenat - $10,000 GTA 6 Pool", pay_model="pool", pool_usd=10000, age_text="1d"), cr, NICHES
    )
    music, _ = extract.score(_c(title="Salsa song edits", kind="music", rate_per_1k=1.0), BY_KEY["clipster"], NICHES)
    assert gta >= 90 and music < 25


def test_site_fee_lowers_pay_points() -> None:
    """Same advertised rate pays less after Content Rewards' 10 % fee than on Vyro (no fee)."""
    c = _c(title="show clips", rate_per_1k=3.0)
    cr, _ = extract.score(c, BY_KEY["contentrewards"], NICHES)
    vyro, _ = extract.score(c, BY_KEY["vyro"], NICHES)
    assert vyro > cr


def test_locked_campaign_is_halved() -> None:
    """Locked / application-only campaigns stay listed but rank lower."""
    open_s, _ = extract.score(_c(title="GTA 6 clips", rate_per_1k=2), BY_KEY["vyro"], NICHES)
    locked, why = extract.score(_c(title="GTA 6 clips", rate_per_1k=2, status="locked"), BY_KEY["vyro"], NICHES)
    assert abs(locked - open_s / 2) <= 0.1 and "locked" in why


def test_gambling_is_excluded_but_not_innocent_words() -> None:
    """Claude's flag or a banned whole word excludes; 'Behemoth' / 'better' don't match 'bet'."""
    assert extract.is_excluded(_c(title="MyStake Reposting", gambling=True), EXCLUDE)
    assert extract.is_excluded(_c(title="WinBit Casino Logo Campaign"), EXCLUDE)
    assert not extract.is_excluded(_c(title="Behemoth! Movie Phase 3"), EXCLUDE)
    assert not extract.is_excluded(_c(title="Better call clips"), EXCLUDE)


def test_new_campaign_alert_shows_clippers_and_share() -> None:
    """The alert tells how crowded a campaign is (and the even split of a pool)."""
    from samclips.core.models import Campaign
    from samclips.services.notify import messages

    c = Campaign(
        title="Kai Cenat - $10,000 GTA 6 Pool Campaign", score=95.0, score_why="", site="contentrewards",
        pay_model="pool", pool_usd=10000.0, creator="Kai Cenat", kind="clipping", platforms=["TikTok"],
        clippers=832, url="u", status="open",
    )  # fmt: skip
    text = messages.campaign("Content Rewards", 0.1, c)
    assert "832 clippers joined" in text and "$12" in text
