"""
tests/test_discover.py — live discovery: matching streams to creators, campaigns and the watchlist.
"""

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Campaign, LiveChannel
from samclips.services import creators
from samclips.services.live import discover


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


def _stream(channel: str, cid: str, handle: str) -> discover.LiveStream:
    return discover.LiveStream(
        "youtube", channel, cid, f"https://www.youtube.com/channel/{cid}", handle, "GTA 6", 100, "u"
    )


def test_enrich_matches_creator_campaign_and_watchlist(temp_db) -> None:  # noqa: ANN001
    """Kai: creator + open campaign, not recorded. Speed: on the watchlist by HANDLE → watching."""
    creators.ensure("Kai Cenat")
    creators.ensure("IShowSpeed")
    with db.session_scope() as s:
        s.add(Campaign(site="contentrewards", key="k1", title="Kai Cenat GTA 6 pool", creator_slug="kai-cenat"))
        s.add(LiveChannel(url="https://www.youtube.com/@IShowSpeed", platform="youtube", handle="@IShowSpeed"))
    kai = _stream("Kai Cenat Live", "UCkai", "@kaicenatlive")
    speed = _stream("IShowSpeed", "UCspeed", "@ishowspeed")
    other = _stream("Snax Gaming", "UCsnax", "@snaxgaming")
    discover._enrich([kai, speed, other])
    assert kai.creator_slug == "kai-cenat" and kai.campaigns == 1 and not kai.watching
    assert speed.watching and other.creator_slug is None and not other.watching
