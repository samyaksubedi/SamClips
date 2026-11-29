"""
tests/test_looks_playbook.py — look rotation (studio/bridge.py, PLAN E) + Creator Playbook (PLAN F).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Channel, Clip, Creator, Moment, Post, Source
from samclips.services import pipeline, playbook
from samclips.services.studio import bridge

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _rotation(monkeypatch, value: str) -> None:  # noqa: ANN001
    """Set the look rotation setting for this test."""
    monkeypatch.setenv("SAMCLIPS_AUTO_LOOK_ROTATION", value)
    config.get_settings.cache_clear()


def test_rotation_never_repeats_the_last_look(temp, monkeypatch) -> None:  # noqa: ANN001
    """Three caption styles → taken in turn, never the same twice in a row; unknown entries skipped."""
    styles = list(__import__("samclips.services.studio.caption_styles", fromlist=["x"]).all_styles())[:3]
    _rotation(monkeypatch, ",".join([*styles, "no-such-look"]))
    assert [lk.style for lk in bridge.rotation()] == styles
    picks = [bridge.pick_look().name for _ in range(7)]
    assert all(a != b for a, b in zip(picks, picks[1:], strict=False))
    assert set(picks) == {f"style:{s}" for s in styles}


def test_weighted_pick_favours_winners_but_tries_all(temp, monkeypatch) -> None:  # noqa: ANN001
    """A look with 10× the views is picked far more often; the weak one still shows up."""
    styles = list(__import__("samclips.services.studio.caption_styles", fromlist=["x"]).all_styles())[:3]
    _rotation(monkeypatch, ",".join(styles))
    weights = {f"style:{styles[0]}": 1.0, f"style:{styles[1]}": 0.1, f"style:{styles[2]}": 0.1}
    counts: dict[str, int] = {}
    for _ in range(300):
        name = bridge.pick_look(weights).name
        counts[name] = counts.get(name, 0) + 1
    assert counts[f"style:{styles[0]}"] > counts[f"style:{styles[1]}"]
    assert counts.get(f"style:{styles[1]}", 0) > 0  # still tried


def test_no_rotation_keeps_the_old_single_settings(temp, monkeypatch) -> None:  # noqa: ANN001
    """Rotation empty + classic captions + no preset → no Studio look at all (as before)."""
    _rotation(monkeypatch, "")
    assert bridge.pick_look() is None and not bridge.active()


def _posts(slug: str, rows: list[tuple[float, str | None, int]]) -> None:
    """Posted clips of `slug`: (clip length, look, views), each posted 2+ days before NOW."""
    sid = pipeline.create_source(f"v-{slug}.mp4", 1, {})
    with db.session_scope() as s:
        s.get(Source, sid).creator_slug = slug
        ch = s.query(Channel).first() or Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        acc = s.query(Account).first() or Account(channel_id=ch.id, platform="tiktok", handle="@c")
        s.add(acc)
        s.flush()
        for i, (length, look, views) in enumerate(rows):
            m = Moment(source_id=sid, start_sec=i * 100, end_sec=i * 100 + length)
            s.add(m)
            s.flush()
            c = Clip(moment_id=m.id, status="approved", duration_sec=length, look=look)
            s.add(c)
            s.flush()
            at = (NOW - timedelta(days=2, hours=i)).replace(tzinfo=None)
            s.add(Post(clip_id=c.id, account_id=acc.id, platform="tiktok", status="posted", scheduled_at=at,
                       posted_at=at, views=views))  # fmt: skip


def test_playbook_learns_length_and_looks(temp) -> None:  # noqa: ANN001
    """Short clips + look A do best → the playbook says so, the prompt mentions it, A gets the top weight."""
    with db.session_scope() as s:
        s.add(Creator(slug="speed", name="IShowSpeed"))
    _posts("speed", [(15, "style:a", 9000), (16, "style:a", 8000), (18, "style:a", 7000),
                     (40, "style:b", 500), (42, "style:b", 300), (45, "style:b", 400)])  # fmt: skip
    data = playbook.build("speed", NOW)
    assert data["length"][0]["label"] == "under 20 s" and data["length"][0]["median"] == 8000
    assert data["looks"][0]["label"] == "style:a"
    w = playbook.look_weights("speed")
    assert w == {"style:a": 1.0, "style:b": 400 / 8000}
    block = playbook.prompt_block("speed")
    assert block and "under 20 s" in block


def test_notes_go_to_claude_and_rebuild_is_weekly(temp) -> None:  # noqa: ANN001
    """Your notes are always in the prompt; a fresh playbook isn't rebuilt, a week-old one is."""
    with db.session_scope() as s:
        s.add(Creator(slug="kai", name="Kai Cenat"))
    playbook.set_notes("kai", "Only clips where he talks to chat")
    assert "talks to chat" in playbook.prompt_block("kai")
    assert playbook.rebuild_due(NOW) == 1  # never built
    assert playbook.rebuild_due(NOW + timedelta(days=1)) == 0
    assert playbook.rebuild_due(NOW + timedelta(days=8)) == 1
    with pytest.raises(ValueError):
        playbook.set_notes("nobody", "x")
