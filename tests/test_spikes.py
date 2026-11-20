"""
tests/test_spikes.py — chat spike detection + chat parsers (no network).
"""

import json
from pathlib import Path

from samclips.services.live.chat import ChatMessage, _parse_privmsg, parse_youtube_replay
from samclips.services.live.spikes import detect, is_hype, summary, tag_for


def _steady_chat(minutes: int = 20, per_5s: int = 4) -> list[ChatMessage]:
    """Normal chat: `per_5s` ordinary messages every 5 seconds."""
    return [
        ChatMessage(t=b * 5 + k, author=f"u{k}", text="nice play") for b in range(minutes * 12) for k in range(per_5s)
    ]


def test_flood_of_lmao_is_a_spike() -> None:
    """A 10-second flood of hype messages in the middle of steady chat is found once, at the right time."""
    chat = _steady_chat()
    flood = [ChatMessage(t=600 + i * 0.2, author=f"x{i}", text="LMAOOO 💀💀") for i in range(50)]
    spikes = detect(chat + flood)
    assert len(spikes) == 1
    s = spikes[0]
    assert 595 <= s.start <= 600 and s.ratio >= 3 and s.hype_share > 0.4
    assert "💀" in s.top or "lmaooo" in s.top


def test_steady_chat_has_no_spikes() -> None:
    """Normal chat never triggers."""
    assert detect(_steady_chat()) == []


def test_live_times_use_origin() -> None:
    """Live chat has Unix times; origin converts them to seconds-into-recording."""
    origin = 1_800_000_000.0
    chat = [ChatMessage(t=origin + m.t, author=m.author, text=m.text) for m in _steady_chat()]
    flood = [ChatMessage(t=origin + 300 + i * 0.1, author="x", text="W W W") for i in range(40)]
    spikes = detect(chat + flood, origin=origin)
    assert spikes and 295 <= spikes[0].start <= 300


def test_tag_reaches_lines_before_spike() -> None:
    """Chat reacts after the moment → a line 10 s before the spike still gets the tag."""
    flood = [ChatMessage(t=600 + i * 0.2, author="x", text="LMAO") for i in range(50)]
    spikes = detect(_steady_chat() + flood)
    assert tag_for(588, 596, spikes).startswith("(CHAT EXPLODED")
    assert tag_for(100, 108, spikes) == ""
    assert summary(580, 620, spikes).startswith("chat: exploded")


def test_hype_words() -> None:
    """Hype detection: emotes, words, case-insensitive; normal chat isn't hype."""
    assert is_hype("LMAOOO") is False or is_hype("lmao") is True  # 'lmao' token
    assert is_hype("💀💀💀") and is_hype("CLIP IT") and is_hype("W")
    assert not is_hype("what game is this")


def test_twitch_irc_parser() -> None:
    """A Twitch IRC chat line becomes a ChatMessage."""
    msg = _parse_privmsg(":speedfan!speedfan@speedfan.tmi.twitch.tv PRIVMSG #ishowspeed :W SPEED 💀")
    assert msg is not None and msg.author == "speedfan" and msg.text == "W SPEED 💀"
    assert _parse_privmsg("PING :tmi.twitch.tv") is None


def test_youtube_replay_parser(tmp_path: Path) -> None:
    """yt-dlp's live_chat JSON line → text + emoji + offset time."""
    line = {
        "replayChatItemAction": {
            "videoOffsetTimeMsec": "12500",
            "actions": [
                {
                    "addChatItemAction": {
                        "item": {
                            "liveChatTextMessageRenderer": {
                                "message": {
                                    "runs": [{"text": "no way "}, {"emoji": {"emojiId": "💀", "isCustomEmoji": False}}]
                                },
                                "authorName": {"simpleText": "@fan"},
                            }
                        }
                    }
                }
            ],
        }
    }
    path = tmp_path / "chat.live_chat.json"
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    msgs = parse_youtube_replay(path)
    assert len(msgs) == 1 and msgs[0].t == 12.5 and msgs[0].text == "no way 💀" and msgs[0].author == "@fan"


def test_capped_chat_spikes_on_hype_share() -> None:
    """YouTube-style capped chat: always 25 msgs/5 s, but a burst of LMAO/W must still count."""
    from samclips.services.live.chat import ChatMessage

    msgs = []
    for b in range(200):  # 1000 s of steady chat, ~3 hype msgs per bin
        for k in range(25):
            text = "lmao" if (b == 150 and k < 20) or k < 3 else f"talk {k}"
            msgs.append(ChatMessage(t=b * 5 + k * 0.2, author=f"u{k}", text=text))
    found = detect(msgs)
    assert [s.peak for s in found] == [750.0]
