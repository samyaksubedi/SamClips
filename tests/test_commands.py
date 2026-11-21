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
    reply = commands.answer(f"/{name}")
    assert reply.text and not reply.text.startswith("⚠️")  # ⚠️ = the command crashed
    if reply.photo is not None:  # boards are temp files the bot deletes after sending
        reply.photo.unlink(missing_ok=True)


def test_help_lists_every_command(tmp_db) -> None:  # noqa: ANN001
    """/help shows all menu commands (not cut off)."""
    reply = commands.answer("/help")
    for cmd, _desc in commands.MENU:
        if cmd != "help":
            assert f"/{cmd}" in reply.text
            # …and each has a tap button that runs it
            assert any(b["callback_data"] == f"cmd:{cmd}" for row in reply.buttons for b in row)


def test_unknown_command_gets_help(tmp_db) -> None:  # noqa: ANN001
    """An unknown command → 'I don't know that one' + the list."""
    text = commands.answer("/dance").text
    assert text.startswith("I don't know that one") and "/status" in text


def test_pause_and_resume(tmp_db) -> None:  # noqa: ANN001
    """/pause writes the flag every process sees; /resume removes it; /status shows it."""
    commands.answer("/pause")
    assert control.is_paused()
    assert "PAUSED" in commands.answer("/status").text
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


def test_join_removes_only_that_button() -> None:
    """Join on a /campaigns board removes that one button; the other campaigns' buttons stay."""
    kb = [
        [{"text": "Rules 1", "callback_data": "cb:7"}, {"text": "Join 1", "callback_data": "cj:7"}],
        [{"text": "Rules 2", "callback_data": "cb:9"}, {"text": "Join 2", "callback_data": "cj:9"}],
        [{"text": "Join 3", "callback_data": "cj:11"}],
    ]
    out = review_bot.without_button(kb, "cj:7")
    assert [b["callback_data"] for row in out for b in row] == ["cb:7", "cb:9", "cj:9", "cj:11"]
    assert review_bot.without_button(kb, "cj:11")[-1][-1]["callback_data"] == "cj:9"  # empty row dropped


def test_boards_draw(tmp_path) -> None:  # noqa: ANN001
    """Every board draws a PNG, with and without pictures (missing photos → initials / gradient)."""
    from PIL import Image

    from samclips.services.notify import boards

    camp = boards.CampaignItem(1, "Kai Cenat - $10,000 GTA 6 Pool Campaign with a very long title that wraps",
                               "Kai Cenat · Content Rewards", None, None, "Kai Cenat",
                               [("$10K pool", "purple"), ("$9K left", "orange")], 95)  # fmt: skip
    cre = boards.CreatorItem(
        "IShowSpeed", None, "9 clips · 100% approved", "0 views · 2 campaigns", ("$2/1K views", "green")
    )
    live = boards.LiveItem("@IShowSpeed", "youtube", None, "recording", "since Sat 18:35 · 5 spikes")
    for path in (boards.campaigns_board([camp] * 5), boards.creators_board([cre] * 4), boards.live_board([live], True)):
        with Image.open(path) as im:
            assert im.width == boards.W and im.height > 300
        path.unlink()
