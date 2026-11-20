"""
indexer/collect.py — find recent Shorts and decide which ones are viral.

Sources (metadata only, nothing is downloaded here):
    * a creator's own Shorts tab   (e.g. https://www.youtube.com/@IShowSpeed/shorts)
    * a YouTube search             (e.g. "ishowspeed gta 6") — catches fan clip channels too

Viral score — raw views are unfair (big channels always get more), so each Short is compared
with its own channel's typical performance:
    viral_score = views_per_day / median views_per_day of that channel's Shorts we found
Channels with fewer than 3 Shorts in the sample are compared with the overall median instead.

RATE BUDGET (YouTube limits per the yt-dlp wiki, Nov 2026: guest ≈ 300 videos/hour
≈ 1000 page requests/hour, logged-in ≈ 2000/hour; fast bursts get flagged on their own;
once flagged, an IP can stay blocked for up to ~1 hour):
    * 2 flat list requests (channel Shorts tab + search)
    * ≤ 45 detail requests, strictly one at a time, random 4–8 s pause between them
    * downloads reuse those details (no second lookup), with yt-dlp's own pauses
    * at the first "confirm you're not a bot" we STOP (retrying only extends the block)
≈ 50 video lookups per run, ~10–15 minutes — far under the hourly limit. The index only
runs every ~2 months per creator/niche, so slow and safe beats fast.
"""

import logging
import random
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

log = logging.getLogger(__name__)

# Longest video we treat as a Short / clip
MAX_SHORT_SEC = 90


@dataclass
class Candidate:
    """One Short with the numbers needed to judge how viral it is."""

    id: str
    url: str
    title: str
    channel: str
    channel_id: str
    duration: float
    views: int
    upload_date: str  # YYYYMMDD
    views_per_day: float = 0.0
    viral_score: float = 0.0
    group: str = ""  # viral | normal | "" (not selected)

    def to_dict(self) -> dict:
        """Plain dict for JSON files."""
        return asdict(self)


class _QuietLogger:
    """yt-dlp logger that drops messages (age-restricted/removed videos are expected and just skipped)."""

    def debug(self, msg: str) -> None:  # noqa: D102
        pass

    warning = error = info = debug


# Titles that are official promo material, not clips (they distort the comparison)
_EXCLUDE_TITLE_WORDS = ("trailer", "official video", "teaser")


def base_opts() -> dict:
    """
    yt-dlp options shared by every indexer request.

    * quiet logger + Node as the JavaScript runtime YouTube needs
    * polite pacing (pause between requests) — many fast requests trigger YouTube's
      "confirm you're not a bot" block
    * optional: use the YouTube login of a browser profile (SAMCLIPS_YTDLP_COOKIES_BROWSER),
      which is what yt-dlp recommends when that block appears. Off unless you set it.
    """
    from samclips.config import get_settings

    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "logger": _QuietLogger(),
        "js_runtimes": {"node": {}, "deno": {}},
        # yt-dlp's own pacing: 1 s between its internal requests, 3–6 s before each download
        "sleep_interval_requests": 1.0,
        "sleep_interval": 3.0,
        "max_sleep_interval": 6.0,
    }
    browser = get_settings().ytdlp_cookies_browser
    if browser:
        # e.g. "brave" or "brave:Profile 2" → (browser, profile)
        name, _, profile = browser.partition(":")
        opts["cookiesfrombrowser"] = (name, profile or None, None, None)
    return opts


def _ydl(extra: dict | None = None):  # noqa: ANN202 - yt_dlp type
    """A quiet, politely paced yt-dlp instance for metadata requests."""
    from yt_dlp import YoutubeDL

    opts = {**base_opts(), "skip_download": True}
    opts.update(extra or {})
    return YoutubeDL(opts)


class YouTubeBlocked(RuntimeError):
    """YouTube answered "Sign in to confirm you're not a bot" — stop now, retry in ~1 hour."""


def _is_block(exc: Exception) -> bool:
    """True if a yt-dlp error is YouTube's bot/rate-limit wall (not just one bad video)."""
    msg = str(exc).lower()
    return "not a bot" in msg or "try again later" in msg or "429" in msg


def list_entries(channel: str | None, query: str | None, per_source: int = 60) -> list[tuple[str, int]]:
    """
    (video_id, view_count) from the creator's Shorts tab and/or a search.

    'Flat' listing = ONE request per source for a whole page of videos (cheap), and it already
    includes view counts. That lets us choose which videos deserve an expensive detail request.
    """
    urls = []
    if channel:
        handle = channel if channel.startswith("http") else f"https://www.youtube.com/{channel.lstrip('/')}"
        urls.append(handle.rstrip("/") + "/shorts")
    if query:
        urls.append(f"ytsearch{per_source}:{query} shorts")

    # One list per source, each in its own order (Shorts tab = newest first; search = relevance)
    lists: list[list[tuple[str, int]]] = []
    seen: set[str] = set()
    with _ydl({"extract_flat": True, "playlistend": per_source}) as ydl:
        for url in urls:
            try:
                info = ydl.extract_info(url, download=False)
            except Exception as exc:  # pragma: no cover - network dependent
                if _is_block(exc):
                    raise YouTubeBlocked(str(exc)) from exc
                log.warning("Could not list %s: %s", url, exc)
                continue
            items = []
            for entry in info.get("entries") or []:
                if entry and entry.get("id") and entry["id"] not in seen:
                    seen.add(entry["id"])
                    items.append((entry["id"], int(entry.get("view_count") or 0)))
            lists.append(items)
    merged = interleave(lists)
    log.info("Listed %d videos", len(merged))
    return merged


def interleave(lists: list[list[tuple[str, int]]]) -> list[tuple[str, int]]:
    """
    Alternate between sources: tab[0], search[0], tab[1], search[1], ...
    So a limited lookup budget covers BOTH the creator's own uploads and fan clip channels.
    (Real run: taking the Shorts tab first used all 45 lookups on the creator's own channel,
    whose uploads have no captions — and the learned style wrongly said "captions off".)
    """
    merged: list[tuple[str, int]] = []
    for i in range(max((len(x) for x in lists), default=0)):
        for items in lists:
            if i < len(items):
                merged.append(items[i])
    return merged


def pick_for_details(entries: list[tuple[str, int]], max_details: int) -> list[str]:
    """
    Choose which listed videos get a detail request (keeps the request budget small).

    Keeps LISTING ORDER (already interleaved: newest creator Shorts ↔ top search results).
    Picking by most views instead wasted lookups — on a big channel the most-viewed Shorts are
    mostly OLD and get dropped by the date filter (real run: only 19 of 43 were recent).
    Viral vs normal is decided afterwards, relative to each channel's own recent clips.
    """
    return [vid for vid, _ in entries[:max_details]]


def fetch_details(ids: list[str]) -> tuple[list[Candidate], dict[str, dict]]:
    """
    Full metadata for each id — ONE AT A TIME with a random 4–8 s pause (see RATE BUDGET).

    Returns (candidates, raw_infos). raw_infos is reused later for downloading, so each
    video is only looked up once. Raises YouTubeBlocked at the first bot-wall answer.
    """
    candidates: list[Candidate] = []
    infos: dict[str, dict] = {}
    with _ydl() as ydl:
        for n, video_id in enumerate(ids, start=1):
            # Human-like pause between videos (yt-dlp also waits 1 s between its own requests)
            if n > 1:
                time.sleep(random.uniform(4.0, 8.0))
            try:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            except Exception as exc:
                if _is_block(exc):
                    raise YouTubeBlocked(str(exc)) from exc
                continue  # private / removed / age-gated → skip just this one
            if not info.get("view_count") or not info.get("upload_date"):
                continue
            infos[video_id] = info
            candidates.append(
                Candidate(
                    id=video_id,
                    url=info.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}",
                    title=info.get("title") or "",
                    channel=info.get("channel") or info.get("uploader") or "",
                    channel_id=info.get("channel_id") or "",
                    duration=float(info.get("duration") or 0),
                    views=int(info["view_count"]),
                    upload_date=info["upload_date"],
                )
            )
            if n % 10 == 0:
                log.info("Details %d/%d", n, len(ids))
    log.info("Got details for %d/%d videos", len(candidates), len(ids))
    return candidates, infos


def score(candidates: list[Candidate], max_age_days: int) -> list[Candidate]:
    """Keep recent Shorts and give each a viral score (see module docstring)."""
    today = datetime.now(UTC).date()
    fresh: list[Candidate] = []
    for c in candidates:
        age = (today - datetime.strptime(c.upload_date, "%Y%m%d").date()).days
        # Only short videos uploaded within the window, and no official trailers/promo uploads
        if c.duration <= 0 or c.duration > MAX_SHORT_SEC or age > max_age_days:
            continue
        if any(word in c.title.lower() for word in _EXCLUDE_TITLE_WORDS):
            continue
        c.views_per_day = c.views / max(1, age)
        fresh.append(c)
    if not fresh:
        return []

    # Typical views/day per channel (only trusted with 3+ samples), and overall
    overall = statistics.median(c.views_per_day for c in fresh)
    by_channel: dict[str, list[float]] = {}
    for c in fresh:
        by_channel.setdefault(c.channel_id, []).append(c.views_per_day)
    for c in fresh:
        samples = by_channel[c.channel_id]
        baseline = statistics.median(samples) if len(samples) >= 3 else overall
        c.viral_score = round(c.views_per_day / max(1.0, baseline), 3)
    return sorted(fresh, key=lambda c: c.viral_score, reverse=True)


def select_groups(scored: list[Candidate], viral_n: int, normal_n: int) -> tuple[list[Candidate], list[Candidate]]:
    """
    Pick the comparison groups:
        viral  = the highest scores (at least 2x their channel's normal)
        normal = clips performing about as usual (0.5x–1.5x), closest to 1.0 first
    """
    viral = [c for c in scored if c.viral_score >= 2.0][:viral_n]
    normal_pool = sorted(
        (c for c in scored if 0.5 <= c.viral_score <= 1.5 and c not in viral), key=lambda c: abs(c.viral_score - 1.0)
    )
    normal = normal_pool[:normal_n]
    for c in viral:
        c.group = "viral"
    for c in normal:
        c.group = "normal"
    return viral, normal
