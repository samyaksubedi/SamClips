"""
posting/links.py — find a post's link when the app didn't see it right after posting.

A post that went LIVE without its link (YouTube Studio hid it, TikTok's profile hadn't listed the new
video yet) is not a failed post — but without the link it can't be submitted to its campaign (Content
Rewards: within 30 min of posting). So the publish job keeps looking right away, for up to ~12 min
(inside the same job: a separate job could wait behind a 12-hour stream being clipped):

    LinkPending                     raised by a poster: the post is live, its link isn't known yet
    resolve(platform, channel, handle, title, since)
                                    look every 90 s; the link, or None after ~12 min
    tiktok_newest(page, user, since)
                                    newest /video/<id> created AFTER `since` — TikTok video ids carry
                                    their creation time (id >> 32 = unix seconds), so an older or pinned
                                    video is never mistaken for the new one
    youtube_by_title(handle, title) the channel's Short with that title (yt-dlp listing of /@handle/shorts)
    youtube_link_in_page(page)      the link anywhere in Studio's dialog, also when scrolled out of view
"""

import logging
import re
import time

from samclips.services.posting.instagram import PostError

log = logging.getLogger(__name__)

TRIES = 8  # × LOOK_EVERY_SEC ≈ 12 min — well inside Content Rewards' 30-minute submit window
LOOK_EVERY_SEC = 90


class LinkPending(PostError):
    """The post is live, but its link wasn't found yet (publisher.py → resolve())."""


# ---------------------------------------------------------------- TikTok


def tiktok_id_time(video_id: str | int) -> int:
    """Unix seconds a TikTok video was created (the top 32 bits of its id)."""
    return int(video_id) >> 32


def tiktok_newest(page, user: str, since: float) -> str | None:  # noqa: ANN001 - Playwright Page
    """
    On the profile page already open: the newest /video/<id> created at or after `since` (2 min of
    clock slack). None = not listed yet. Never returns an older or pinned video.
    """
    hrefs = page.evaluate("() => [...document.querySelectorAll(\"a[href*='/video/']\")].map(a => a.href)")
    ids = {int(m.group(1)) for h in hrefs if (m := re.search(r"/video/(\d{15,})", h or ""))}
    fresh = [i for i in ids if tiktok_id_time(i) >= since - 120]
    return f"https://www.tiktok.com/@{user}/video/{max(fresh)}" if fresh else None


# Where to look: TikTok Studio's post list shows a new video at once (with its link); the public
# profile grid can stay EMPTY for the account itself for a long time (seen 2026-11-22: "0 videos")
TIKTOK_PLACES = ("https://www.tiktok.com/tiktokstudio/content", "https://www.tiktok.com/@{user}")


def find_tiktok_on_page(page, user: str, since: float) -> str | None:  # noqa: ANN001 - Playwright Page
    """Studio's post list first, then the profile — the new video's link, or None."""
    from samclips.services.browser.session import pause

    for place in TIKTOK_PLACES:
        page.goto(place.format(user=user), wait_until="domcontentloaded", timeout=60_000)
        pause(8, 10)
        url = tiktok_newest(page, user, since)
        if url:
            return url
    return None


def find_tiktok(channel: str, handle: str, since: float) -> str | None:
    """Open the channel's bot browser and look for the new video (Studio's post list, then the profile)."""
    from samclips.services.browser.session import open_browser

    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        return find_tiktok_on_page(page, handle.lstrip("@"), since)


# ---------------------------------------------------------------- YouTube


def _norm_title(text: str) -> str:
    """Compare titles loosely: no #shorts, no punctuation, lower case."""
    text = re.sub(r"#shorts\b", "", text or "", flags=re.I)
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def youtube_by_title(handle: str, title: str) -> str | None:
    """The channel's Short (newest first) whose title matches — the one just published."""
    from samclips.services.indexer.collect import _ydl

    want = _norm_title(title)
    try:
        with _ydl({"extract_flat": True, "playlistend": 15}) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/@{handle.lstrip('@')}/shorts", download=False)
    except Exception as exc:  # channel page not reachable / rate-limited → try again later
        log.warning("Couldn't list @%s's Shorts: %s", handle, exc)
        return None
    for e in info.get("entries") or []:
        if e and want and _norm_title(e.get("title") or "") == want:
            vid = e.get("id") or ""
            return f"https://www.youtube.com/shorts/{vid}" if vid else e.get("url")
    return None


def youtube_link_in_page(page) -> str | None:  # noqa: ANN001 - Playwright Page
    """The new video's link anywhere in Studio's upload dialog — also when it's scrolled out of view."""
    m = re.search(r"https://(?:youtu\.be/|(?:www\.)?youtube\.com/shorts/)[\w-]{11}", page.content())
    return m.group(0) if m else None


# ---------------------------------------------------------------- look until found


def resolve(platform: str, channel: str, handle: str, title: str, since: float) -> str | None:
    """Look for the live post's link every 90 s for ~12 min. The link, or None (user submits by hand)."""
    for attempt in range(1, TRIES + 1):
        try:
            if platform == "tiktok":
                url = find_tiktok(channel, handle, since)
            elif platform == "youtube":
                url = youtube_by_title(handle, title)
            else:
                return None
        except Exception as exc:  # noqa: BLE001 - busy browser / network hiccup → just look again
            log.warning("Looking for the %s link failed (%s)", platform, exc)
            url = None
        if url:
            log.info("%s link found on try %d: %s", platform, attempt, url)
            return url
        if attempt < TRIES:
            time.sleep(LOOK_EVERY_SEC)
    return None
