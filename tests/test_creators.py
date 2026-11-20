"""
tests/test_creators.py — creator matching/merging and learning from rejected clips (throw-away DB).
"""

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Clip, Creator, Moment, Source
from samclips.services import creators, pipeline


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """An empty data folder + database for this test only."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_same_creator_spelled_differently_is_one(temp_db) -> None:  # noqa: ANN001
    """'kaicenat' (Twitch handle) and 'Kai Cenat' (campaign) are the same creator, nicely named."""
    a = creators.ensure("kaicenat")
    b = creators.ensure("Kai Cenat")
    c = creators.ensure("@KaiCenat")
    assert a == b == c == "kai-cenat"
    with db.session_scope() as s:
        assert [r.name for r in s.query(Creator).all()] == ["Kai Cenat"]


def test_match_is_whole_word_and_longest_alias_wins(temp_db) -> None:  # noqa: ANN001
    """'Speed' matches IShowSpeed as a word, never inside 'Speedrun'."""
    creators.ensure("IShowSpeed")
    creators.ensure("Kai Cenat")
    assert creators.match("Kai Cenat - $10,000 GTA 6 Pool Campaign") == "kai-cenat"
    assert creators.match("Speed reacts to GTA 6") == "ishowspeed"
    assert creators.match("Minecraft Speedrun clips") is None
    assert creators.match(None) is None


def test_source_gets_its_creator_from_the_style_option(temp_db) -> None:  # noqa: ANN001
    """Adding a video with creator style 'ishowspeed' links it to IShowSpeed."""
    sid = pipeline.create_source("a.mp4", 1, {"creator": "ishowspeed"})
    with db.session_scope() as s:
        assert s.get(Source, sid).creator_slug == "ishowspeed"


def test_rejected_hooks_reach_claudes_prompt(temp_db) -> None:  # noqa: ANN001
    """The playbook for a new video of a creator lists their recently rejected hooks + reasons."""
    old = pipeline.create_source("old.mp4", 1, {"creator": "ishowspeed"})
    with db.session_scope() as s:
        m = Moment(source_id=old, start_sec=0, end_sec=30, hook="Speed eats a sandwich")
        s.add(m)
        s.flush()
        s.add(Clip(moment_id=m.id, status="rejected", reject_reason="Weak moment"))
    new = pipeline.create_source("new.mp4", 1, {"creator": "ishowspeed"})
    playbook = pipeline._playbook_for(new) or ""
    assert "REJECTED" in playbook and "Speed eats a sandwich" in playbook and "Weak moment" in playbook
