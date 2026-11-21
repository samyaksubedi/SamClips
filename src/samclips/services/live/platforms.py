"""
live/platforms.py — which platform a channel is on, is it live right now, and its stream URL.

All of it goes through yt-dlp (maintained, handles YouTube / Twitch / Kick changes for us).
Each "is live?" check is ONE request per channel; the watcher spaces them minutes apart, far
below YouTube's ~300 videos/hour guest limit.
"""

import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)


class _Quiet:
    """yt-dlp logger that drops messages ("channel is not currently live" is normal)."""

    def debug(self, msg: str) -> None:  # noqa: D102
        pass

    warning = error = info = debug


@dataclass
class Channel:
    """A normalised channel reference."""

    platform: str  # youtube | twitch | kick
    handle: str  # e.g. "kaicenat" or "@IShowSpeed"
    url: str  # canonical channel URL

    @property
    def live_url(self) -> str:
        """URL that points at the channel's CURRENT live stream (if any)."""
        return f"{self.url}/live" if self.platform == "youtube" else self.url


def parse_channel(text: str) -> Channel:
    """
    Accept many forms and normalise them:
        https://www.twitch.tv/kaicenat · twitch:kaicenat
        https://www.youtube.com/@IShowSpeed · youtube:@IShowSpeed · https://youtube.com/@x/live
        https://kick.com/adinross · kick:adinross
        https://www.youtube.com/watch?v=ID (a video/live link → its channel, one request)
    """
    text = text.strip()
    # Short forms "twitch:name" / "kick:name" / "youtube:@handle"
    m = re.match(r"^(twitch|kick|youtube):(.+)$", text, re.I)
    if m:
        platform, handle = m.group(1).lower(), m.group(2).strip().strip("/")
        if platform == "youtube" and not handle.startswith(("@", "channel/")):
            handle = "@" + handle
        base = {"twitch": "https://www.twitch.tv/", "kick": "https://kick.com/", "youtube": "https://www.youtube.com/"}
        return Channel(platform, handle, base[platform] + handle)
    if "twitch.tv/" in text:
        handle = text.split("twitch.tv/")[1].split("/")[0].split("?")[0]
        return Channel("twitch", handle.lower(), f"https://www.twitch.tv/{handle.lower()}")
    if "kick.com/" in text:
        handle = text.split("kick.com/")[1].split("/")[0].split("?")[0]
        return Channel("kick", handle.lower(), f"https://kick.com/{handle.lower()}")
    # A video / live link (watch?v=…, youtu.be/…, /live/ID, /shorts/ID) → find its channel
    if _YT_VIDEO.search(text):
        return _channel_of_video(text)
    if "youtube.com/" in text:
        path = text.split("youtube.com/")[1].split("?")[0].rstrip("/")
        path = path.removesuffix("/live").removesuffix("/streams")
        return Channel("youtube", path, f"https://www.youtube.com/{path}")
    raise ValueError(f"Unrecognised channel: {text!r} (use a Twitch/YouTube/Kick channel URL)")


# YouTube links that point at ONE video, not a channel
_YT_VIDEO = re.compile(r"(youtube\.com/(watch\?|live/[\w-]{6,}|shorts/)|youtu\.be/)", re.I)


def _channel_of_video(url: str) -> Channel:
    """
    The channel a YouTube video/live link belongs to (one yt-dlp request).
    We watch CHANNELS, so the next stream is caught too and layouts are cached per channel.
    """
    from yt_dlp import YoutubeDL

    opts = {"quiet": True, "no_warnings": True, "logger": _Quiet(), "skip_download": True}
    opts["js_runtimes"] = {"node": {}, "deno": {}}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
    handle = info.get("uploader_id") or ""  # e.g. "@IShowSpeed"
    if not handle.startswith("@"):
        handle = f"channel/{info['channel_id']}" if info.get("channel_id") else ""
    if not handle:
        raise ValueError(f"Could not find the channel of {url!r}")
    return Channel("youtube", handle, f"https://www.youtube.com/{handle}")


@dataclass
class LiveInfo:
    """What we know about a stream that is live right now."""

    title: str
    # HLS playlists ffmpeg records from (expire after some hours). Twitch/Kick: 1 URL with video+audio.
    # YouTube live now serves video and audio separately → 2 URLs [video, audio] merged while recording.
    stream_urls: list[str]
    webpage_url: str  # the live video page (YouTube: watch?v=..., needed for chat)
    video_id: str


def _bot_cookies() -> tuple | None:
    """
    yt-dlp cookies for YouTube's "confirm you're not a bot" check: the setting ytdlp_cookies_browser,
    else a logged-in bot browser (ask = Google account, then the posting channels). None if none.
    """
    from samclips import paths
    from samclips.config import get_settings

    chosen = get_settings().ytdlp_cookies_browser
    if chosen:
        name, _, profile = chosen.partition(":")
        return (name, profile or None, None, None)
    root = paths.data_dir() / "browser"
    for folder in [root / "ask", *sorted(p for p in root.iterdir() if p.is_dir() and p.name not in ("ask", "hub"))]:
        if (folder / "Default" / "Network" / "Cookies").exists() or (folder / "Default" / "Cookies").exists():
            return ("brave", str(folder / "Default"), None, None)
    return None


def check_live(channel: Channel, max_height: int = 1080) -> LiveInfo | None:
    """
    Is the channel live? If yes, return the stream details (incl. a recordable URL); else None.
    One yt-dlp request.

    Twitch / Kick with developer-app credentials in .env (live/official_api.py): the official API
    answers "is live?" first, so offline channels cost no yt-dlp call at all.
    """
    from yt_dlp import YoutubeDL

    from samclips.services.live import official_api

    # Official API first (Twitch/Kick, when set up): offline → done; API trouble (None) → yt-dlp decides
    api_title = ""
    if channel.platform in ("twitch", "kick"):
        status = official_api.is_live(channel.platform, channel.handle)
        if status is not None and not status.live:
            return None
        api_title = status.title if status else ""

    opts = {
        "quiet": True,
        "no_warnings": True,
        "logger": _Quiet(),
        "skip_download": True,
        # ONE stream with picture + sound together first (YouTube live HLS 91–96 / 300–301, Twitch, Kick):
        # recording YouTube's separate video + audio streams and joining them left the Speed clips'
        # picture late vs the voice (2026-11-20/22). Separate streams only if no combined one exists.
        "format": (
            f"best[height<={max_height}][vcodec!=none][acodec!=none]"
            f"/bv*[height<={max_height}]+ba/best[height<={max_height}]/best"
        ),
        "js_runtimes": {"node": {}, "deno": {}},
    }
    try:
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(channel.live_url, download=False)
        except Exception as exc:
            # YouTube's "Sign in to confirm you're not a bot" → once more with a bot browser's cookies
            cookies = _bot_cookies() if "not a bot" in str(exc).lower() else None
            if not cookies:
                raise
            with YoutubeDL({**opts, "cookiesfrombrowser": cookies}) as ydl:
                info = ydl.extract_info(channel.live_url, download=False)
    except Exception as exc:
        # "not currently live" / "This live event will begin in..." are the normal offline answers
        msg = str(exc).lower()
        if not any(s in msg for s in ("not currently live", "offline", "will begin", "not live", "no video formats")):
            log.debug("Live check %s failed: %s", channel.url, exc)
        return None
    # A /live URL can resolve to a playlist (YouTube) — take the first live entry
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e and e.get("is_live")]
        if not entries:
            return None
        info = entries[0]
    if not info.get("is_live"):
        return None
    # Two formats (video + audio) or one combined format
    urls = [f["url"] for f in info.get("requested_formats") or [] if f.get("url")] or (
        [info["url"]] if info.get("url") else []
    )
    if not urls:
        return None
    return LiveInfo(
        title=info.get("title") or api_title or channel.handle,
        stream_urls=urls,
        webpage_url=info.get("webpage_url") or channel.live_url,
        video_id=str(info.get("id") or ""),
    )
