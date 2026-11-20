"""
live/kick_chat.py — read Kick live chat as a guest over Kick's Centrifugo websocket.

Since 2026-10-13 kick.com's own chat runs on Centrifugo (the old Pusher app key is dead).
Reading chat WITHOUT an account works exactly like the kick.com page does it:

    1. POST web.kick.com/api/v1/realtime/auth/connection {"client_id": <uuid>}
         → a guest token (JWT, valid ~45 minutes)
    2. POST web.kick.com/api/v1/realtime/connection
         → the websocket URL (a region chosen by load balancing; any region serves any chat)
    3. open the websocket with Origin https://kick.com (other origins get 403), then send
         {"id":1,"connect":{"token":…}}  and  {"id":2,"subscribe":{"channel":"chatrooms.<id>.v2"}}
    4. the server sends {} every ~25 s → we answer {} (pong); before the token runs out we
       send {"refresh": {"token": <new guest token>}}

Chat messages come as publications carrying the same payload Pusher did
(App\\Events\\ChatMessageEvent with sender.username + content).

Politeness: Kick blocks IPs that reconnect too often, so after a refused / terminal close we wait
5, 10, 20, then 30 minutes (plus a random bit) before trying again with a NEW guest session.
"""

import json
import logging
import random
import re
import threading
import time
import uuid
from collections.abc import Iterator

from samclips.services.live.chat import ChatMessage

log = logging.getLogger(__name__)

_WEB = "https://web.kick.com/api/v1/realtime"
_ORIGIN = "https://kick.com"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
_DEFAULT_WS = "wss://realtime.us-east-1.platform.kick.com/connection/websocket"
BACKOFF_MIN = (5, 10, 20, 30)  # minutes to wait after refusals in a row
# Centrifugo close codes 3500-3999 / 4500-4999 = "don't reconnect the same way" (terminal)
_TERMINAL = re.compile(r"\b(3[5-9]\d\d|4[5-9]\d\d)\b")


def chatroom_id(channel: str) -> int | None:
    """Kick's numeric chatroom id for a channel slug (kick.com's own website API, no login)."""
    import httpx

    try:
        resp = httpx.get(
            f"https://kick.com/api/v2/channels/{channel}",
            headers={"User-Agent": _UA, "Accept": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        return int(resp.json()["chatroom"]["id"])
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("Could not get Kick chatroom id for %s: %s", channel, exc)
        return None


def guest_session() -> tuple[str, str]:
    """A fresh guest token + websocket URL (a new client id each time, like a new browser tab)."""
    import httpx

    client_id = str(uuid.uuid4())
    headers = {
        "User-Agent": _UA,
        "Origin": _ORIGIN,
        "Referer": _ORIGIN + "/",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    with httpx.Client(headers=headers, timeout=15) as http:
        # 1. Guest token (its subject is "guest:…"; no account, no cookies)
        tok = http.post(f"{_WEB}/auth/connection", json={"client_id": client_id})
        tok.raise_for_status()
        token = tok.json()["data"]["token"]
        # 2. Which server to connect to (the known default is kept if this call ever changes)
        url = _DEFAULT_WS
        try:
            body = {
                "client": {"id": client_id, "type": "web"},
                "capabilities": {"accepted_providers": [{"provider": "centrifugo"}]},
            }
            conn = http.post(f"{_WEB}/connection", json=body)
            conn.raise_for_status()
            for c in conn.json()["data"]["connections"]:
                if c.get("provider") == "centrifugo" and (c.get("credentials") or {}).get("url"):
                    url = c["credentials"]["url"]
                    break
        except Exception as exc:  # pragma: no cover - network dependent
            log.debug("Kick connection lookup failed (%s) — using %s", exc, url)
    return token, url


def _decode(value: object) -> dict | None:
    """Kick nests JSON inside JSON strings → decode a string once more (None if it isn't JSON)."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            out = json.loads(value)
        except ValueError:
            return None
        return out if isinstance(out, dict) else None
    return None


def parse_frame(raw: str, now: float | None = None) -> tuple[list[dict], list[ChatMessage]]:
    """
    Split one websocket frame into (control replies, chat messages).

    A frame may hold several JSON objects, one per line. Publications look like
    {"push": {"channel": …, "pub": {"data": {"event": "App\\Events\\ChatMessageEvent", "data": "<json>"}}}};
    everything else (connect/subscribe/refresh replies, the {} ping, errors, disconnects) is a reply.
    """
    now = time.time() if now is None else now
    replies: list[dict] = []
    chat: list[ChatMessage] = []
    for line in raw.splitlines():
        # Each non-empty line is one JSON object
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        pub = ((obj.get("push") or {}).get("pub") or {}).get("data")
        if pub is None:
            replies.append(obj)
            continue
        # A publication → keep only chat messages (subs, bans, pins, polls aren't needed)
        envelope = _decode(pub)
        if not envelope or not str(envelope.get("event", "")).endswith("ChatMessageEvent"):
            continue
        data = _decode(envelope.get("data")) or {}
        author = (data.get("sender") or {}).get("username", "")
        chat.append(ChatMessage(t=now, author=author, text=str(data.get("content", ""))))
    return replies, chat


def is_terminal(error_text: str) -> bool:
    """A refusal / terminal close code → wait long before a new guest session."""
    low = error_text.lower()
    return any(w in low for w in ("refused", "403", "permission denied")) or bool(_TERMINAL.search(error_text))


def backoff_seconds(strikes: int) -> float:
    """5, 10, 20, then 30 minutes (× 1.0–1.25 at random) for the 1st, 2nd, 3rd, 4th+ refusal."""
    minutes = BACKOFF_MIN[min(strikes, len(BACKOFF_MIN) - 1)]
    return minutes * 60 * random.uniform(1.0, 1.25)


def kick_live(channel: str, stop: threading.Event | None = None) -> Iterator[ChatMessage]:
    """Yield live Kick chat messages until `stop` is set (reconnects by itself, see module docstring)."""
    stop = stop or threading.Event()
    room = chatroom_id(channel)
    if room is None:
        return
    from websockets.sync.client import connect

    strikes = 0  # refusals in a row (→ longer waits); reset once the chat feed is subscribed
    while not stop.is_set():
        wait_sec = 30.0  # an ordinary drop: try again in 30 s
        try:
            token, url = guest_session()
            with connect(url, origin=_ORIGIN, user_agent_header=_UA, open_timeout=15) as ws:
                # Connect with the guest token, then subscribe to the chat feed
                ws.send(json.dumps({"id": 1, "connect": {"token": token, "name": "js"}}))
                ws.send(json.dumps({"id": 2, "subscribe": {"channel": f"chatrooms.{room}.v2"}}))
                ttl, token_at, next_id = 2700.0, time.time(), 3
                while not stop.is_set():
                    # Refresh ~5 min before the guest token expires (same connection, new token)
                    if time.time() - token_at > ttl - 300:
                        token, _ = guest_session()
                        ws.send(json.dumps({"id": next_id, "refresh": {"token": token}}))
                        next_id, token_at = next_id + 1, time.time()
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    replies, chat = parse_frame(str(raw))
                    for r in replies:
                        if r == {}:  # server ping → pong
                            ws.send("{}")
                        elif "connect" in r:
                            ttl = float(r["connect"].get("ttl") or ttl)
                        elif r.get("id") == 2 and "subscribe" in r:
                            strikes = 0
                            log.info("Kick chat connected: %s (room %s)", channel, room)
                        elif "error" in r:
                            raise ConnectionError(f"Kick refused: {r['error']}")
                        elif "disconnect" in (r.get("push") or {}):
                            raise ConnectionError(f"Kick disconnected: {r['push']['disconnect']}")
                    yield from chat
        except Exception as exc:  # pragma: no cover - network dependent
            text = str(exc)
            if is_terminal(text):
                wait_sec = backoff_seconds(strikes)
                strikes += 1
            log.warning("Kick chat %s stopped (%s) — retrying in %.0f s", channel, text[:200], wait_sec)
        if not stop.is_set():
            stop.wait(wait_sec)
