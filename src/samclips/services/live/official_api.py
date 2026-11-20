"""
live/official_api.py — "is this channel live?" through Twitch's and Kick's OFFICIAL developer APIs.

Why: the watcher checks every channel every few minutes. Asking the official APIs is the
approved way (no page scraping), costs one tiny JSON request, and gives the stream title even
before yt-dlp is called. yt-dlp is then only used when the channel IS live (to get the
recordable stream URL).

Setup (once, free) — both use an "app access token" (client-credentials grant, no user login):
    Twitch: https://dev.twitch.tv/console/apps → Register → Client ID + New Secret
            .env: SAMCLIPS_TWITCH_CLIENT_ID=…  SAMCLIPS_TWITCH_CLIENT_SECRET=…
    Kick:   https://kick.com/settings/developer → Create app → Client ID + Client Secret
            .env: SAMCLIPS_KICK_CLIENT_ID=…  SAMCLIPS_KICK_CLIENT_SECRET=…
Without these settings nothing changes: platforms.check_live() keeps using yt-dlp alone.

    status = is_live("twitch", "kaicenat")   # → LiveStatus(live=True, title="…") or None (no API / error)
"""

import logging
import time
from dataclasses import dataclass

import httpx

from samclips.config import get_settings

log = logging.getLogger(__name__)

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_STREAMS_URL = "https://api.twitch.tv/helix/streams"
KICK_TOKEN_URL = "https://id.kick.com/oauth/token"
KICK_CHANNELS_URL = "https://api.kick.com/public/v1/channels"

# Cached app tokens: platform → (token, expires_at Unix time)
_tokens: dict[str, tuple[str, float]] = {}


@dataclass
class LiveStatus:
    """The official API's answer for one channel."""

    live: bool
    title: str = ""
    viewers: int | None = None


def configured(platform: str) -> bool:
    """True when the developer app credentials for this platform are in .env."""
    s = get_settings()
    if platform == "twitch":
        return bool(s.twitch_client_id and s.twitch_client_secret)
    if platform == "kick":
        return bool(s.kick_client_id and s.kick_client_secret)
    return False


def _app_token(platform: str) -> str:
    """An app access token (client-credentials grant), cached until shortly before it expires."""
    cached = _tokens.get(platform)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    s = get_settings()
    # Both platforms take the same form-encoded client-credentials request
    if platform == "twitch":
        url, cid, secret = TWITCH_TOKEN_URL, s.twitch_client_id, s.twitch_client_secret
    else:
        url, cid, secret = KICK_TOKEN_URL, s.kick_client_id, s.kick_client_secret
    resp = httpx.post(
        url, data={"client_id": cid, "client_secret": secret, "grant_type": "client_credentials"}, timeout=15
    )
    resp.raise_for_status()
    body = resp.json()
    token = body["access_token"]
    _tokens[platform] = (token, time.time() + float(body.get("expires_in") or 3600))
    return token


def is_live(platform: str, handle: str) -> LiveStatus | None:
    """
    Ask the official API whether `handle` is live. None = no credentials / the API failed
    (the caller then falls back to yt-dlp, so a broken API never stops recording).
    """
    if not configured(platform):
        return None
    try:
        if platform == "twitch":
            return _twitch(handle.lower())
        return _kick(handle.lower())
    except httpx.HTTPStatusError as exc:
        # 401 = the cached token went bad → forget it so the next check gets a new one
        if exc.response.status_code == 401:
            _tokens.pop(platform, None)
        log.warning("%s API live check for %s failed: %s", platform, handle, exc)
    except Exception as exc:  # network down etc.
        log.warning("%s API live check for %s failed: %s", platform, handle, exc)
    return None


def _twitch(login: str) -> LiveStatus:
    """Twitch Helix: GET /helix/streams?user_login=… → a non-empty list while live."""
    s = get_settings()
    resp = httpx.get(
        TWITCH_STREAMS_URL,
        params={"user_login": login},
        headers={"Client-Id": s.twitch_client_id or "", "Authorization": f"Bearer {_app_token('twitch')}"},
        timeout=15,
    )
    resp.raise_for_status()
    streams = [x for x in resp.json().get("data", []) if x.get("type") == "live"]
    if not streams:
        return LiveStatus(live=False)
    return LiveStatus(live=True, title=streams[0].get("title") or "", viewers=streams[0].get("viewer_count"))


def _kick(slug: str) -> LiveStatus:
    """Kick public API: GET /public/v1/channels?slug=… → data[0].stream.is_live."""
    resp = httpx.get(
        KICK_CHANNELS_URL,
        params={"slug": slug},
        headers={"Authorization": f"Bearer {_app_token('kick')}", "Accept": "application/json"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json().get("data") or []
    if not data:
        return LiveStatus(live=False)
    stream = data[0].get("stream") or {}
    return LiveStatus(
        live=bool(stream.get("is_live")),
        title=data[0].get("stream_title") or "",
        viewers=stream.get("viewer_count"),
    )
