"""
live/chat.py — read chat messages from live streams and from stream replays.

Every reader yields ChatMessage(t, author, text) where `t` is:
    * live readers   → wall-clock time (Unix seconds) when the message arrived
    * replay readers → seconds from the start of the video
so spike detection works the same on both.

Readers:
    twitch_live(channel)    Twitch's public chat server (IRC), anonymous + read-only, no account
    youtube_live(url)       YouTube live chat, followed live with yt-dlp
    kick_live(channel)      Kick's public Pusher websocket (best effort; Kick changes often)
    youtube_replay(url)     chat replay of a finished YouTube stream, downloaded with yt-dlp
"""

import json
import logging
import random
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class ChatMessage:
    """One chat message."""

    t: float  # live: Unix time · replay: seconds into the video
    author: str
    text: str

    def to_json(self) -> str:
        """One line for the chat log file (JSON Lines)."""
        return json.dumps({"t": round(self.t, 2), "a": self.author, "m": self.text}, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> "ChatMessage":
        """Read one line of a chat log file."""
        d = json.loads(line)
        return cls(t=float(d["t"]), author=d.get("a", ""), text=d.get("m", ""))


def read_log(path: Path) -> list[ChatMessage]:
    """Load a JSON Lines chat log (skips broken lines)."""
    messages = []
    if not path.exists():
        return messages
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            messages.append(ChatMessage.from_json(line))
        except (ValueError, KeyError):
            continue
    return messages


# ----------------------------------------------------------------- Twitch (IRC)


def twitch_live(channel: str, stop: threading.Event | None = None) -> Iterator[ChatMessage]:
    """
    Yield live Twitch chat messages until `stop` is set or the connection drops for good.

    Twitch lets anyone READ chat anonymously with a "justinfan<number>" nickname — no login,
    no token, nothing sent to chat.
    """
    stop = stop or threading.Event()
    channel = channel.lower().lstrip("#").split("/")[-1]
    while not stop.is_set():
        try:
            with socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=30) as sock:
                # Anonymous read-only login, then join the channel's chat room
                nick = f"justinfan{random.randint(10000, 99999)}"
                sock.sendall(f"NICK {nick}\r\nJOIN #{channel}\r\n".encode())
                sock.settimeout(1.0)
                buffer = ""
                log.info("Twitch chat connected: #%s", channel)
                while not stop.is_set():
                    try:
                        data = sock.recv(65536).decode("utf-8", errors="replace")
                    except TimeoutError:
                        continue
                    if not data:
                        break  # server closed the connection → reconnect
                    buffer += data
                    # IRC lines end with \r\n; keep any unfinished line in the buffer
                    *lines, buffer = buffer.split("\r\n")
                    for line in lines:
                        if line.startswith("PING"):
                            # Keep-alive: answer or Twitch disconnects us
                            sock.sendall(line.replace("PING", "PONG", 1).encode() + b"\r\n")
                            continue
                        msg = _parse_privmsg(line)
                        if msg:
                            yield msg
        except OSError as exc:
            log.warning("Twitch chat #%s disconnected (%s) — reconnecting in 5 s", channel, exc)
        if not stop.is_set():
            stop.wait(5)


def _parse_privmsg(line: str) -> ChatMessage | None:
    """':nick!nick@nick.tmi.twitch.tv PRIVMSG #chan :hello' → ChatMessage."""
    if " PRIVMSG #" not in line or not line.startswith(":"):
        return None
    prefix, _, rest = line[1:].partition(" PRIVMSG #")
    _, _, text = rest.partition(" :")
    return ChatMessage(t=time.time(), author=prefix.split("!")[0], text=text)


# ----------------------------------------------------------------- YouTube live (yt-dlp, followed live)


def youtube_live(url: str, stop: threading.Event | None = None, work_dir: Path | None = None) -> Iterator[ChatMessage]:
    """
    Yield live YouTube chat messages.

    yt-dlp (actively maintained) can FOLLOW a live chat: it keeps appending messages to a
    ".live_chat.json.part" file while the stream runs. We run it in the background and read
    new lines as they appear. (The old chat-downloader library no longer works for YouTube live.)
    """
    import subprocess
    import sys
    import tempfile

    stop = stop or threading.Event()
    work = Path(work_dir or tempfile.mkdtemp(prefix="samclips_ytchat_"))
    work.mkdir(parents=True, exist_ok=True)
    while not stop.is_set():
        # Start yt-dlp following only the chat (no video download)
        for old in work.glob("chat.live_chat.json*"):
            old.unlink(missing_ok=True)
        cmd = [
            sys.executable, "-m", "yt_dlp", "--js-runtimes", "node", "-q", "--no-warnings",
            "--skip-download", "--write-subs", "--sub-langs", "live_chat",
            "-o", str(work / "chat.%(ext)s"), url,
        ]  # fmt: skip
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log.info("YouTube live chat following: %s", url)
        position = 0
        try:
            while not stop.is_set():
                # The file grows while live (.part) and is renamed when the stream ends
                path = next(
                    (p for p in (work / "chat.live_chat.json.part", work / "chat.live_chat.json") if p.exists()), None
                )
                if path is not None:
                    with path.open("r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(position)
                        chunk = fh.read()
                        # Only complete lines; keep a half-written last line for next time
                        complete, _, _ = chunk.rpartition("\n")
                        if complete:
                            position += len(complete.encode("utf-8")) + 1
                            for line in complete.splitlines():
                                for msg in _parse_replay_line(line):
                                    msg.t = time.time()  # live: arrival time
                                    yield msg
                if proc.poll() is not None:
                    return  # yt-dlp finished → the stream is over
                stop.wait(1.0)
        finally:
            if proc.poll() is None:
                proc.terminate()


def _parse_replay_line(line: str) -> list[ChatMessage]:
    """One line of yt-dlp's live_chat JSON → the text messages in it (t = seconds into the video)."""
    try:
        entry = json.loads(line)
    except ValueError:
        return []
    replay = entry.get("replayChatItemAction") or {}
    offset_ms = replay.get("videoOffsetTimeMsec")
    messages = []
    for action in replay.get("actions", []):
        item = (action.get("addChatItemAction") or {}).get("item") or {}
        renderer = item.get("liveChatTextMessageRenderer")
        if not renderer:
            continue
        # A message is a list of "runs": plain text pieces and emojis
        parts = []
        for run in (renderer.get("message") or {}).get("runs", []):
            if "text" in run:
                parts.append(run["text"])
            elif "emoji" in run:
                emoji = run["emoji"]
                # Standard emoji → the character itself; channel emotes → their :shortcut:
                parts.append(
                    emoji.get("emojiId") if not emoji.get("isCustomEmoji") else (emoji.get("shortcuts") or [""])[0]
                )
        author = (renderer.get("authorName") or {}).get("simpleText") or ""
        t = int(offset_ms) / 1000 if offset_ms is not None else 0.0
        messages.append(ChatMessage(t=t, author=author, text="".join(p for p in parts if p)))
    return messages


# ----------------------------------------------------------------- Kick (Pusher websocket, best effort)

# Public Pusher app key that kick.com's own website uses for chat
_KICK_PUSHER = "wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679?protocol=7&client=js&version=8.4.0&flash=false"


def kick_chatroom_id(channel: str) -> int | None:
    """Kick's numeric chatroom id for a channel slug (Kick's API is often behind bot protection)."""
    import httpx

    try:
        resp = httpx.get(
            f"https://kick.com/api/v2/channels/{channel}",
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        return int(resp.json()["chatroom"]["id"])
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("Could not get Kick chatroom id for %s: %s", channel, exc)
        return None


def kick_live(channel: str, stop: threading.Event | None = None) -> Iterator[ChatMessage]:
    """
    Yield live Kick chat messages via Kick's public websocket (best effort).

    ⚠ Since 2026-10-13 Kick moved chat from Pusher to Centrifugo (token via
    web.kick.com/api/v1/realtime/auth/connection) and rejects IPs that reconnect too often, so
    the Pusher connection below fails with "App key ... not in this cluster". Porting to
    Centrifugo is a TODO (PLAN.md). Until then Kick streams are still RECORDED, and moment
    detection falls back to audio energy. We try once and stop instead of hammering Kick.
    """
    stop = stop or threading.Event()
    room = kick_chatroom_id(channel)
    if room is None:
        return
    from websockets.sync.client import connect

    while not stop.is_set():
        try:
            with connect(_KICK_PUSHER, open_timeout=15) as ws:
                ws.send(
                    json.dumps({"event": "pusher:subscribe", "data": {"auth": "", "channel": f"chatrooms.{room}.v2"}})
                )
                log.info("Kick chat connected: %s (room %s)", channel, room)
                while not stop.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    event = json.loads(raw)
                    if event.get("event") == "pusher:ping":
                        ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                    elif event.get("event", "").endswith("ChatMessageEvent"):
                        data = json.loads(event.get("data") or "{}")
                        yield ChatMessage(
                            t=time.time(),
                            author=(data.get("sender") or {}).get("username", ""),
                            text=data.get("content", ""),
                        )
        except Exception as exc:  # pragma: no cover - network dependent
            # "not in this cluster" = Kick's Pusher app is gone → don't retry (see docstring)
            if "not in this cluster" in str(exc):
                log.warning(
                    "Kick chat unavailable (Kick moved to Centrifugo) — using audio energy only for %s", channel
                )
                return
            log.warning("Kick chat %s disconnected (%s) — reconnecting in 30 s", channel, exc)
        if not stop.is_set():
            stop.wait(30)


# ----------------------------------------------------------------- YouTube replay (yt-dlp)


def youtube_replay(url: str, out_dir: Path) -> list[ChatMessage]:
    """
    Download the chat replay of a finished YouTube livestream (yt-dlp's "live_chat" subtitle)
    and return messages with `t` = seconds into the video. [] if the video has no chat replay.
    """
    from yt_dlp import YoutubeDL

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "chat_replay.live_chat.json"
    if not target.exists():
        opts = {
            "skip_download": True,
            "writesubtitles": True,
            "subtitleslangs": ["live_chat"],
            "outtmpl": str(out_dir / "chat_replay.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "js_runtimes": {"node": {}, "deno": {}},
        }
        try:
            with YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as exc:  # pragma: no cover - network dependent
            log.warning("No YouTube chat replay for %s: %s", url, exc)
            return []
    if not target.exists():
        return []
    return parse_youtube_replay(target)


def parse_youtube_replay(path: Path) -> list[ChatMessage]:
    """Parse yt-dlp's live_chat JSON Lines file into ChatMessages (t = seconds into the video)."""
    messages: list[ChatMessage] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        messages += _parse_replay_line(line)
    return messages
