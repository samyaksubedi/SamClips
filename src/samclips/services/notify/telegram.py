"""
notify/telegram.py — send alerts to the user's Telegram (PLAN 7b).

Setup (once):
    1. In Telegram, message @BotFather → /newbot → copy the token
    2. Put it in .env:  SAMCLIPS_TELEGRAM_BOT_TOKEN=123456:ABC...
    3. Send any message to your new bot, then run `samclips telegram setup`
       → it finds your chat id and saves it to .env

notify() never raises: an alert that can't be sent must not break a job or the live loop.
Without a token it only logs (so everything works before Telegram is set up).
"""

import logging
import time

import httpx

from samclips.config import PROJECT_ROOT, get_settings

log = logging.getLogger(__name__)

_API = "https://api.telegram.org/bot{token}/{method}"
_last_sent: dict[str, float] = {}  # alert key → when it was last sent (for cooldowns)


def notify(text: str, *, key: str | None = None, cooldown_sec: float = 0) -> bool:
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
    try:
        resp = httpx.post(
            _API.format(token=settings.telegram_bot_token, method="sendMessage"),
            json={"chat_id": settings.telegram_chat_id, "text": text, "disable_web_page_preview": True},
            timeout=15,
        )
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
