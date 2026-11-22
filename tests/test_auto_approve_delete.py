"""
tests/test_auto_approve_delete.py — auto-approve ≥ score (both kinds of clips) and "Delete everywhere"
(non-campaign clips only). Throw-away DB, no browser / Telegram.
"""

from datetime import UTC, datetime

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Channel, Clip, Moment, Post, Source
from samclips.services import pipeline
from samclips.services.posting import deleter, scheduler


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


def _clip(score: float) -> int:
    with db.session_scope() as s:
        src = Source(url="u", kind="local")
        s.add(src)
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30, hook="h", score=score)
        s.add(m)
        s.flush()
        c = Clip(moment_id=m.id, status="pending_review", file_path="x.mp4")
        s.add(c)
        s.flush()
        return c.id


def test_auto_approve_only_at_or_above_the_score(temp_db, monkeypatch) -> None:  # noqa: ANN001
    sent = []
    monkeypatch.setattr("samclips.services.notify.telegram.notify", lambda text, **kw: sent.append(kw) or True)
    monkeypatch.setattr(scheduler, "on_approved", lambda cid: [])
    high, low = _clip(93), _clip(80)
    assert pipeline.auto_approve(high) is True
    assert pipeline.auto_approve(low) is False
    with db.session_scope() as s:
        assert (s.get(Clip, high).status, s.get(Clip, low).status) == ("approved", "pending_review")
    # One message per clip: the PREVIEW says "Auto-approved" and has Undo instead of Approve / Reject
    from samclips.services.notify import review_bot

    assert review_bot._auto_approved_status(high).startswith("🤖 Auto-approved")
    assert review_bot._auto_approved_status(low) is None
    assert review_bot._undo_buttons(high)["inline_keyboard"][0][0]["callback_data"] == f"ua:{high}"


def test_auto_approve_off(temp_db, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_AUTO_APPROVE_SCORE", "0")
    config.get_settings.cache_clear()
    assert pipeline.auto_approve(_clip(99)) is False


def _post(clip_id: int, status: str, campaign_id: int | None = None) -> int:
    with db.session_scope() as s:
        ch = s.query(Channel).first() or Channel(name="C", slug="c")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="instagram", handle="@x")
        s.add(acc)
        s.flush()
        p = Post(clip_id=clip_id, account_id=acc.id, platform="instagram", status=status, campaign_id=campaign_id,
                 scheduled_at=datetime.now(UTC), post_url="https://www.instagram.com/reel/abc/")  # fmt: skip
        s.add(p)
        s.flush()
        return p.id


def test_delete_everywhere_refuses_campaign_clips(temp_db) -> None:  # noqa: ANN001
    cid = _clip(95)
    _post(cid, "posted", campaign_id=7)
    with pytest.raises(deleter.NotAllowed):
        deleter.delete_clip_everywhere(cid)


def test_delete_everywhere_deletes_live_and_cancels_scheduled(temp_db, monkeypatch) -> None:  # noqa: ANN001
    cid = _clip(95)
    live, waiting = _post(cid, "posted"), _post(cid, "scheduled")
    monkeypatch.setattr(deleter, "_instagram", lambda channel, url: True)
    r = deleter.delete_clip_everywhere(cid)
    assert r == {"deleted": ["instagram"], "failed": [], "cancelled": 1}
    with db.session_scope() as s:
        assert (s.get(Post, live).status, s.get(Post, waiting).status) == ("deleted", "cancelled")
