"""
tracker/stats.py — read a post's public numbers (views, likes, comments).

    numbers = fetch("youtube", "https://youtube.com/shorts/abc", channel="clipped-in-vice")

Ways, tried in order:
    youtube    1. official YouTube Data API (videos.list statistics) with the channel's token
                  (`samclips youtube connect <channel>` — the same login uploads use)
               2. yt-dlp (public page data)
    instagram  yt-dlp — first as a guest, then with the channel bot browser's cookies
    tiktok, x  yt-dlp

Returns None when nothing could be read (the tracker keeps the old numbers and tries later).
"""

import logging
import re
from dataclasses import dataclass

from samclips import paths

log = logging.getLogger(__name__)


@dataclass
class Numbers:
    """A post's public numbers at one moment."""

    views: int
    likes: int | None = None
    comments: int | None = None


class StatsError(RuntimeError):
    """The numbers couldn't be read (message says why)."""


def fetch(platform: str, url: str, *, channel: str | None = None) -> Numbers:
    """Read the post's numbers now. Raises StatsError if no method worked."""
    errors: list[str] = []
    if platform == "youtube" and channel:
        try:
            return _youtube_api(url, channel)
        except Exception as exc:  # not connected / quota / network → try yt-dlp
            errors.append(f"API: {str(exc).splitlines()[0][:120]}")
    try:
        return _ytdlp(url)
    except Exception as exc:
        errors.append(f"yt-dlp: {str(exc).splitlines()[0][:120]}")
    # Instagram often hides numbers from guests → the channel's logged-in bot browser cookies
    if platform == "instagram" and channel:
        try:
            return _ytdlp(url, cookies_from=str(paths.browser_dir(channel)))
        except Exception as exc:
            errors.append(f"yt-dlp+cookies: {str(exc).splitlines()[0][:120]}")
    raise StatsError("; ".join(errors) or "no method available")


def youtube_id(url: str) -> str | None:
    """The 11-character video id in any YouTube link (shorts/, watch?v=, youtu.be/)."""
    m = re.search(r"(?:shorts/|v=|youtu\.be/|live/)([\w-]{11})", url)
    return m.group(1) if m else None


def _youtube_api(url: str, channel: str) -> Numbers:
    """YouTube Data API: videos.list(part=statistics) — 1 quota unit per call (10,000/day free)."""
    from samclips.services.posting import youtube

    vid = youtube_id(url)
    if not vid:
        raise StatsError(f"not a YouTube video link: {url}")
    yt = youtube._service(channel)  # raises PermissionError when the channel isn't connected
    items = yt.videos().list(part="statistics", id=vid).execute().get("items", [])
    if not items:
        raise StatsError("video not found (deleted or private?)")
    st = items[0].get("statistics", {})
    return Numbers(
        views=int(st.get("viewCount", 0)),
        likes=_int(st.get("likeCount")),
        comments=_int(st.get("commentCount")),
    )


def _ytdlp(url: str, cookies_from: str | None = None) -> Numbers:
    """yt-dlp's page data: view_count / like_count / comment_count (no download)."""
    from yt_dlp import YoutubeDL

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "js_runtimes": {"node": {}, "deno": {}},
    }
    if cookies_from:
        # ("brave", <profile folder>) → the bot browser's own cookies (its saved login)
        opts["cookiesfrombrowser"] = ("brave", cookies_from, None, None)
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    views = info.get("view_count")
    if views is None:
        # Instagram Reels sometimes only give a "play_count"
        views = info.get("play_count")
    if views is None:
        raise StatsError("the page didn't show a view count")
    return Numbers(views=int(views), likes=_int(info.get("like_count")), comments=_int(info.get("comment_count")))


def _int(value: object) -> int | None:
    """int or None (APIs send numbers as strings, or leave them out when hidden)."""
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
