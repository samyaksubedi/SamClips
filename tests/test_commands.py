"""
tests/test_commands.py — Telegram mini dashboard: command parsing, replies, pause/resume, and that
only the configured chat gets answers (throw-away DB, Telegram calls faked).
"""

import pytest

from samclips import config
from samclips.core import control, db
from samclips.services.notify import commands, review_bot


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Empty temp DB + data folder."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_parse() -> None:
    """Commands with @botname / arguments; plain text isn't a command."""
    assert commands.parse("/status") == "status"
    assert commands.parse("/Status@SamClipsBot now") == "status"
    assert commands.parse("hello") is None
    assert commands.parse("/") is None


@pytest.mark.parametrize("name", ["help", "status", "posts", "campaigns", "creators", "live", "earnings", "summary"])
def test_every_command_answers_on_empty_db(tmp_db, name) -> None:  # noqa: ANN001
    """Each command returns text without crashing, even with no data yet."""
    text, _buttons = commands.answer(f"/{name}")
    assert text and not text.startswith("⚠️")  # ⚠️ = the command crashed


def test_help_lists_every_command(tmp_db) -> None:  # noqa: ANN001
    """/help shows all menu commands (not cut off)."""
    text, _ = commands.answer("/help")
    for cmd, _desc in commands.MENU:
        assert f"/{cmd}" in text


def test_unknown_command_gets_help(tmp_db) -> None:  # noqa: ANN001
    """An unknown command → 'I don't know that one' + the list."""
    text, _ = commands.answer("/dance")
    assert text.startswith("I don't know that one") and "/status" in text


def test_pause_and_resume(tmp_db) -> None:  # noqa: ANN001
    """/pause writes the flag every process sees; /resume removes it; /status shows it."""
    commands.answer("/pause")
    assert control.is_paused()
    assert "PAUSED" in commands.answer("/status")[0]
    commands.answer("/resume")
    assert not control.is_paused()


def test_heartbeat(tmp_db) -> None:  # noqa: ANN001
    """A fresh heartbeat = alive; none = not."""
    assert not control.alive("worker")
    control.beat("worker")
    assert control.alive("worker")


def test_only_configured_chat_is_answered(tmp_db, monkeypatch) -> None:  # noqa: ANN001
    """Messages from other chats are ignored; the right chat gets a sendMessage."""
    monkeypatch.setenv("SAMCLIPS_TELEGRAM_CHAT_ID", "42")
    config.get_settings.cache_clear()
    sent = []
    monkeypatch.setattr(review_bot, "_call", lambda method, payload, timeout=20: sent.append((method, payload)) or {})
    review_bot.handle_message({"chat": {"id": 999}, "text": "/status"})
    assert sent == []
    review_bot.handle_message({"chat": {"id": 42}, "text": "just chatting"})
    assert sent == []
    review_bot.handle_message({"chat": {"id": 42}, "text": "/status"})
    assert sent and sent[0][0] == "sendMessage" and "Status" in sent[0][1]["text"]
