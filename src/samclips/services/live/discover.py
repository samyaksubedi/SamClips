"""
live/discover.py — "who is live in GTA 6 right now?" (PLAN 2b: discovery).

    find(query)        YouTube live search (one request) → streams + viewer counts, each matched to
                       a creator and their open campaigns, and whether we already record them
    alert_new()        Telegram: creators with an OPEN CAMPAIGN who are live and not on the watchlist,
                       with a [🔴 Record] button (adds them to the live watchlist)

YouTube only: Twitch / Kick have no keyless search we may use. Creators you care about on any
platform are watched by live/campaign_watch.py (joined campaigns + creators you clipped).
"""

import logging
import time
from dataclasses import asdict, dataclass

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator, LiveChannel
from samclips.services import creators
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify

log = logging.getLogger(__name__)

# YouTube search with the "Live" filter
_SEARCH = "https://www.youtube.com/results?search_query={q}&sp=EgJAAQ%253D%253D"
_cache: dict[str, tuple[float, list]] = {}  # query → (time, results): one search per 5 min max
CACHE_SEC = 300


@dataclass
class LiveStream:
    """One live stream found by the search."""

    platform: str
    channel: str  # channel name
    channel_id: str
    channel_url: str
    handle: str  # "@IShowSpeed" (the watchlist may store channels by handle)
    title: str
    viewers: int
    video_url: str
    creator_slug: str | None = None
    creator_name: str | None = None
    campaigns: int = 0  # open campaigns for this creator
    best_campaign: str | None = None
    watching: bool = False  # already on our live watchlist

    def to_dict(self) -> dict:
        return asdict(self)


def find(query: str = "gta 6", limit: int = 20) -> list[LiveStream]:
    """Live streams for `query`, campaign creators first, then by viewers."""
    cached = _cache.get(query)
    if cached and time.time() - cached[0] < CACHE_SEC:
        return cached[1]
    from samclips.services.indexer.collect import _ydl

    with _ydl({"extract_flat": True, "playlistend": limit}) as ydl:
        info = ydl.extract_info(_SEARCH.format(q=query.replace(" ", "+")), download=False)
    streams: list[LiveStream] = []
    for e in info.get("entries") or []:
        if not e or e.get("live_status") != "is_live":
            continue
        # Without a channel id we can't match / record it (and "" would match every watched URL)
        if not e.get("channel_id"):
            continue
        streams.append(
            LiveStream(
                platform="youtube",
                channel=e.get("channel") or "",
                channel_id=e["channel_id"],
                channel_url=e.get("channel_url") or "",
                handle=(e.get("uploader_id") or "").lower(),
                title=e.get("title") or "",
                viewers=int(e.get("concurrent_view_count") or 0),
                video_url=e.get("url") or "",
            )
        )
    _enrich(streams)
    streams.sort(key=lambda x: (x.campaigns == 0, -x.viewers))
    _cache[query] = (time.time(), streams)
    return streams


def _enrich(streams: list[LiveStream]) -> None:
    """Attach creator, open campaigns and 'already watching' to each stream."""
    with session_scope() as s:
        watched = {(c.url or "").lower() for c in s.scalars(select(LiveChannel)).all()}
        for st in streams:
            keys = [k for k in (st.channel_id.lower(), st.handle) if k]
            st.watching = any(k in w for k in keys for w in watched)
            slug = creators.match(st.channel) or creators.match(st.title)
            if not slug:
                continue
            st.creator_slug = slug
            row = s.scalars(select(Creator).where(Creator.slug == slug)).first()
            st.creator_name = row.name if row else slug
            camps = s.scalars(
                select(Campaign)
                .where(Campaign.creator_slug == slug, Campaign.status == "open", Campaign.gambling.is_(False),
                       Campaign.left_at.is_(None))
                .order_by(Campaign.score.desc())
            ).all()
            st.campaigns = len(camps)
            st.best_campaign = camps[0].title if camps else None


def alert_new(query: str = "gta 6") -> int:
    """Telegram for live campaign creators we don't record yet (each at most twice a day)."""
    sent = 0
    for st in find(query):
        if st.campaigns == 0 or st.watching:
            continue
        text = messages.build(
            "🔴",
            f"{st.creator_name or st.channel} is live",
            headline=st.title[:100],
            facts=[
                ("👀", f"{st.viewers:,} watching on YouTube"),
                ("🎯", f"Open campaign: {st.best_campaign}" if st.best_campaign else None),
            ],
            note="Tap Record to clip this stream live.",
        )
        buttons = [[{"text": "🔴 Record", "callback_data": f"lr:{st.channel_id}"}]]
        if notify(text, key=f"discover_{st.channel_id}", cooldown_sec=12 * 3600, buttons=buttons):
            sent += 1
    return sent


def record(channel_id: str) -> int:
    """Put a discovered YouTube channel on the live watchlist (the watcher starts recording it)."""
    from samclips.services.live.watcher import add_channel

    slug = None
    for st in _cache.get("gta 6", (0, []))[1]:
        if st.channel_id == channel_id:
            slug = st.creator_slug
    return add_channel(f"https://www.youtube.com/channel/{channel_id}", niche="gta", creator=slug, language="en")
