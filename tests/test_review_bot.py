"""
tests/test_review_bot.py — Telegram review buttons (Telegram itself is faked; throw-away database).
"""

from types import SimpleNamespace

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Clip, Moment, Source
from samclips.services.notify import review_bot

CHAT = "12345"


@pytest.fixture
def clip_id(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """A temp DB with one clip waiting for review; Telegram calls are recorded, not sent."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    monkeypatch.setattr(
        review_bot,
        "get_settings",
        lambda: SimpleNamespace(
            telegram_bot_token="t", telegram_chat_id=CHAT, telegram_clip_previews=True, api_host="h", api_port=1
        ),
    )
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(review_bot, "_call", lambda method, payload, timeout=20: calls.append((method, payload)) or {})
    with db.session_scope() as s:
        src = Source(url="a.mp4", kind="local", title="Speed stream")
        s.add(src)
        s.flush()
        m = Moment(source_id=src.id, start_sec=1, end_sec=30, hook="Speed screams", score=88)
        s.add(m)
        s.flush()
        clip = Clip(moment_id=m.id, status="pending_review")
        s.add(clip)
        s.flush()
        cid = clip.id
    review_bot._test_calls = calls  # type: ignore[attr-defined]
    yield cid
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _press(data: str, chat: str = CHAT) -> dict:
    """A fake Telegram button press."""
    return {"id": "q1", "data": data, "message": {"chat": {"id": int(chat)}, "message_id": 7}}


def _status(cid: int) -> tuple[str, str | None]:
    with db.session_scope() as s:
        c = s.get(Clip, cid)
        return c.status, c.reject_reason


def test_approve_button(clip_id) -> None:  # noqa: ANN001
    """✅ → approved, caption updated, buttons removed."""
    review_bot.handle_press(_press(f"a:{clip_id}"))
    assert _status(clip_id) == ("approved", None)
    methods = [m for m, _ in review_bot._test_calls]  # type: ignore[attr-defined]
    assert "editMessageCaption" in methods and "answerCallbackQuery" in methods


def test_reject_asks_reason_then_saves_it(clip_id) -> None:  # noqa: ANN001
    """❌ → reason keyboard (nothing saved yet) → tap a reason → rejected with that reason."""
    review_bot.handle_press(_press(f"r:{clip_id}"))
    assert _status(clip_id)[0] == "pending_review"
    review_bot.handle_press(_press(f"rj:{clip_id}:crop"))
    assert _status(clip_id) == ("rejected", "Bad crop / layout")


def test_other_chats_cannot_press_buttons(clip_id) -> None:  # noqa: ANN001
    """A press from any chat except the configured one changes nothing."""
    review_bot.handle_press(_press(f"a:{clip_id}", chat="999"))
    assert _status(clip_id)[0] == "pending_review"


def test_caption_shows_hook_score_and_detector() -> None:
    """The caption under the preview has the essentials."""
    text = review_bot._caption(
        {
            "id": 5,
            "hook": "Speed screams",
            "score": 88,
            "duration": 31,
            "title": "",
            "source": "x",
            "detector": "audio",
            "picked_by": "gemini",
        }  # fmt: skip
    )
    assert "<b>Clip #5 · score 88 · 31s</b>" in text and "“Speed screams”" in text
    assert "audio spike · Gemini pick" in text
