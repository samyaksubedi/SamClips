"""
tests/test_healing_kick_speakers.py — pure logic of the newer pieces (no browser / network / GPU):
    * self-healing selector store (trial → confirmed / discarded, fixes tried first)
    * Kick Centrifugo frame parsing + backoff
    * "who is speaking" word → speaker matching and the streamer-only filter
    * official Twitch / Kick live-check answers (HTTP faked)
    * the 1080p cap for long YouTube VODs
"""

import json

import pytest

from samclips import config
from samclips.services.browser import healing
from samclips.services.ingest import service as ingest
from samclips.services.live import kick_chat, official_api
from samclips.services.transcribe.schemas import Word
from samclips.services.transcribe.speakers import Turn, filter_streamer, main_speaker, speaker_of


@pytest.fixture
def data_dir(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Settings pointed at a temp data folder."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    yield tmp_path
    config.get_settings.cache_clear()


# ---------------------------------------------------------------- self-healing store


def test_fix_tried_first_then_confirmed(data_dir) -> None:  # noqa: ANN001
    """A saved fix comes before the code's selectors; confirm() makes it permanent."""
    defaults = ["svg[aria-label='New post']"]
    assert healing.selectors("instagram", "create", defaults) == defaults
    healing.save_fix("instagram", "create", "svg[aria-label='Create']", "Create button")
    assert healing.selectors("instagram", "create", defaults)[0] == "svg[aria-label='Create']"
    assert healing.all_fixes()["instagram"]["create"]["status"] == "trial"
    assert healing.confirm("instagram") == ["create"]
    assert healing.all_fixes()["instagram"]["create"]["status"] == "confirmed"
    assert healing.confirm("instagram") == []  # nothing left to confirm


def test_trials_discarded_but_confirmed_kept(data_dir) -> None:  # noqa: ANN001
    """A failed dry run forgets TRIAL fixes only."""
    healing.save_fix("yt", "next", "#next", "Next")
    healing.confirm("yt")
    healing.save_fix("yt", "done", "#done2", "Done")
    assert healing.discard_trials("yt") == ["done"]
    assert set(healing.all_fixes()["yt"]) == {"next"}
    assert healing.clear("yt") == 1 and healing.all_fixes() == {}


def test_repair_respects_daily_budget(data_dir, monkeypatch) -> None:  # noqa: ANN001
    """With the daily limit used up, Claude isn't asked."""
    monkeypatch.setenv("SAMCLIPS_HEAL_PER_DAY", "0")
    config.get_settings.cache_clear()
    called = []
    monkeypatch.setattr(healing, "_ask_claude", lambda *a: called.append(1) or ["x"])
    assert healing.repair(object(), "s", "k", "thing", [], live=False) is None
    assert called == []


# ---------------------------------------------------------------- Kick chat


def _pub(content: str, user: str, *, as_string: bool = True) -> str:
    """A Centrifugo publication like Kick sends (inner data JSON-in-a-string)."""
    inner = {"content": content, "sender": {"username": user}}
    data = {"event": "App\\Events\\ChatMessageEvent", "data": json.dumps(inner) if as_string else inner}
    return json.dumps({"push": {"channel": "chatrooms.1.v2", "pub": {"data": data}}})


def test_kick_frame_with_replies_and_chat() -> None:
    """One frame, several lines: connect reply, ping, two chat messages, a non-chat event."""
    other = json.dumps({"push": {"channel": "c", "pub": {"data": {"event": "App\\Events\\PinnedMessageEvent"}}}})
    connect = '{"id":1,"connect":{"client":"x","ttl":2700,"ping":25}}'
    frame = "\n".join([connect, "{}", _pub("W", "a"), _pub("LOL", "b", as_string=False), other])
    replies, chat = kick_chat.parse_frame(frame, now=5.0)
    assert {} in replies and any("connect" in r for r in replies)
    assert [(m.author, m.text, m.t) for m in chat] == [("a", "W", 5.0), ("b", "LOL", 5.0)]


def test_kick_terminal_and_backoff() -> None:
    """Refusals / terminal close codes wait 5 → 10 → 20 → 30 min (+ up to 25 %)."""
    assert kick_chat.is_terminal("server rejected WebSocket connection: HTTP 403")
    assert kick_chat.is_terminal("received 3501 (private use) bad request")
    assert not kick_chat.is_terminal("received 3005 reconnect")
    assert 300 <= kick_chat.backoff_seconds(0) <= 375
    assert 1800 <= kick_chat.backoff_seconds(9) <= 2250


# ---------------------------------------------------------------- who is speaking


W = [
    Word(text=t, start=s, end=s + 0.4)
    for t, s in [("yo", 0.0), ("chat", 0.5), ("NPC", 2.0), ("line", 2.5), ("bro", 4.0)]
]


def test_speaker_matching_and_streamer_filter() -> None:
    """Words in the NPC's turn are dropped; the streamer (most talking time) keeps theirs."""
    turns = [Turn(0.0, 1.0, "S0"), Turn(1.9, 3.0, "S1"), Turn(3.9, 6.0, "S0")]
    assert main_speaker(turns) == "S0"
    assert speaker_of(W[2], turns) == "S1"
    assert [w.text for w in filter_streamer(W, turns)] == ["yo", "chat", "bro"]


def test_single_speaker_keeps_everything() -> None:
    """One voice only (or no turns) → nothing is filtered."""
    assert filter_streamer(W, [Turn(0, 10, "S0")]) == W
    assert filter_streamer(W, []) == W


def test_caption_words_noop_without_setup(data_dir) -> None:  # noqa: ANN001
    """Default policy 'all' (or no token) never touches the words."""
    from samclips.services.transcribe import speakers

    assert speakers.caption_words(None, W, 0, 5) == W  # type: ignore[arg-type]


# ---------------------------------------------------------------- official APIs


class _Resp:
    """Tiny stand-in for an httpx response."""

    def __init__(self, body: dict):
        self._body = body
        self.status_code = 200

    def json(self) -> dict:
        return self._body

    def raise_for_status(self) -> None:
        pass


def test_official_api_off_without_credentials(data_dir) -> None:  # noqa: ANN001
    """No developer app in .env → None (yt-dlp decides as before)."""
    assert official_api.is_live("twitch", "kaicenat") is None


def test_twitch_and_kick_answers(data_dir, monkeypatch) -> None:  # noqa: ANN001
    """Live / offline answers of both APIs are read correctly."""
    for k in ("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET", "KICK_CLIENT_ID", "KICK_CLIENT_SECRET"):
        monkeypatch.setenv(f"SAMCLIPS_{k}", "x")
    config.get_settings.cache_clear()
    official_api._tokens.clear()
    monkeypatch.setattr(official_api.httpx, "post", lambda *a, **k: _Resp({"access_token": "t", "expires_in": 3600}))
    answers = {
        official_api.TWITCH_STREAMS_URL: {"data": [{"type": "live", "title": "GTA RP", "viewer_count": 5}]},
        official_api.KICK_CHANNELS_URL: {"data": [{"stream_title": "x", "stream": {"is_live": False}}]},
    }
    monkeypatch.setattr(official_api.httpx, "get", lambda url, **k: _Resp(answers[url]))
    tw = official_api.is_live("twitch", "KaiCenat")
    assert tw and tw.live and tw.title == "GTA RP" and tw.viewers == 5
    kk = official_api.is_live("kick", "adinross")
    assert kk is not None and not kk.live


# ---------------------------------------------------------------- 1080p cap


def test_long_youtube_vod_capped(data_dir) -> None:  # noqa: ANN001
    """≥ 60 min YouTube → 1080p; short or non-YouTube → normal 1440p."""
    yt = "https://www.youtube.com/watch?v=abcdefghijk"
    assert ingest.download_height(yt, duration_sec=3 * 3600) == 1080
    assert ingest.download_height(yt, duration_sec=20 * 60) == 1440
    assert ingest.download_height("https://www.twitch.tv/videos/1", duration_sec=3 * 3600) == 1440
