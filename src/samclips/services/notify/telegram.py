"""
notify/telegram.py — send alerts to the user's Telegram (PLAN 7b).

Setup (once):
    1. In Telegram, message @BotFather → /newbot → copy the token
    2. Put it in .env:  SAMCLIPS_TELEGRAM_BOT_TOKEN=123456:ABC...
    3. Send any message to your new bot, then run `samclips telegram setup`
       → it finds your chat id and saves it to .env

notify() never raises: an alert that can't be sent must not break a job or the live loop.
Without a token it only logs (so everything works before Telegram is set up).
Messages are Telegram HTML built by notify/messages.py (one layout for every alert).
"""

import html
import json
import logging
import re
import time

import httpx

from samclips.config import PROJECT_ROOT, get_settings

log = logging.getLogger(__name__)

_API = "https://api.telegram.org/bot{token}/{method}"
_last_sent: dict[str, float] = {}  # alert key → when it was last sent (for cooldowns)


def notify(text: str, *, key: str | None = None, cooldown_sec: float = 0, buttons: list | None = None) -> bool:
    """
    Send `text` to the user's Telegram. Returns True if it was sent.

    `key` + `cooldown_sec`: the same kind of alert (e.g. "low_ram") is sent at most once per
    cooldown, so a lasting problem doesn't spam the phone.
    """
    if key and cooldown_sec and time.time() - _last_sent.get(key, 0) < cooldown_sec:
        return False
    if key:
        _last_sent[key] = time.time()
    settings = get_settings()
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        log.info("[alert, Telegram not set up] %s", text)
        return False
    url = _API.format(token=settings.telegram_bot_token, method="sendMessage")
    body = {"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:  # rows of {"text", "callback_data"} → tappable buttons under the message
        body["reply_markup"] = {"inline_keyboard": buttons}
    try:
        resp = httpx.post(url, json=body, timeout=15)
        if resp.status_code == 400:
            # Formatting rejected (bad HTML) → send the same text as plain text rather than nothing
            plain = re.sub(r"<[^>]+>", "", text)
            resp = httpx.post(url, json={**body, "text": html.unescape(plain), "parse_mode": None}, timeout=15)
        resp.raise_for_status()
        return True
    except Exception as exc:  # network down, bad token, ... → log only
        log.warning("Telegram alert failed: %s", exc)
        return False


def find_chat_id(token: str) -> str | None:
    """The chat id of the latest message sent to the bot (the user messages it once during setup)."""
    resp = httpx.get(_API.format(token=token, method="getUpdates"), timeout=15)
    resp.raise_for_status()
    updates = resp.json().get("result") or []
    for update in reversed(updates):
        chat = (update.get("message") or {}).get("chat") or {}
        if chat.get("id") is not None:
            return str(chat["id"])
    return None


def save_to_env(name: str, value: str) -> None:
    """Set NAME=value in the project's .env (created if missing; an existing line is replaced)."""
    env = PROJECT_ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    lines = [ln for ln in lines if not ln.startswith(f"{name}=")] + [f"{name}={value}"]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    get_settings.cache_clear()  # reload settings with the new value


def notify_photo(photo, caption: str, buttons: list | None = None) -> bool:  # noqa: ANN001 - Path
    """Send a picture with an HTML caption (+ optional tap buttons, like `notify`). Never raises."""
    settings = get_settings()
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        log.info("[photo alert, Telegram not set up] %s", caption)
        return False
    try:
        data = {"chat_id": settings.telegram_chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
        if buttons:  # multipart form → the keyboard goes as a JSON string
            data["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        with open(photo, "rb") as fh:
            resp = httpx.post(
                _API.format(token=settings.telegram_bot_token, method="sendPhoto"),
                data=data,
                files={"photo": ("picture.png", fh, "image/png")},
                timeout=60,
            )
        resp.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Telegram photo failed: %s", exc)
        return False
