"""
scout/campaign_clips.py — make clips FOR a campaign, following its rules (PLAN Phase 6b).

    start(campaign_id)          footage from the brief's links → queued videos tagged with the campaign
    brief_for_source(sid)       the brief of the campaign a video belongs to (None for normal videos)
    rules_block(brief)          campaign rules as text for Claude's moment-finding prompt
    apply_to_pick(pick, ...)    post caption + hashtags that satisfy the rules (required tags,
                                creator name, disclosure) — deterministic, so nothing is forgotten

Footage links in a brief can be: a direct video (YouTube / Twitch VOD / Drive / file) → used as is;
a YouTube channel (@handle) → its newest long live streams / videos; a Twitch channel → its newest
VODs. Only a few listing requests per campaign (YouTube rate limits, see indexer/collect.py).
"""

import logging
import re

from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator

log = logging.getLogger(__name__)

MIN_FOOTAGE_SEC = 20 * 60  # a channel's videos shorter than this aren't stream footage (Shorts, trailers)


def start(campaign_id: int, videos: int = 2, clips_per_video: int | None = None) -> list[int]:
    """Queue the newest footage of the campaign as videos to clip. Returns the source ids."""
    from samclips.services import pipeline

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise ValueError(f"Campaign {campaign_id} not found")
        if not c.brief:
            raise ValueError(f"Read the campaign's rules first (`samclips scout rules {campaign_id}`)")
        brief, creator, niche = c.brief, c.creator_slug, "gta" if "gta" in (c.title or "").lower() else None
        name = _creator_name(s, creator) or c.creator
    urls = footage_urls(brief.get("source_videos") or [], videos)
    if not urls:
        raise ValueError("No footage links found in the campaign's rules")
    source_ids = []
    for url in urls:
        options = {
            "campaign_id": campaign_id,
            "creator": creator,
            "creator_name": name,
            "niche": niche,
            "language": "en" if (brief.get("language") or "").lower().startswith("en") else None,
        }
        sid, _job = pipeline.queue_source(url, clips_per_video, options)
        source_ids.append(sid)
        log.info("Campaign #%d: queued %s as video #%d", campaign_id, url, sid)
    return source_ids


def footage_urls(links: list[str], videos: int) -> list[str]:
    """Turn the brief's footage links into concrete video URLs (newest first, up to `videos`)."""
    out: list[str] = []
    for raw in links:
        url = raw if raw.startswith("http") else f"https://{raw.lstrip('/')}"
        if _is_single_video(url):
            out.append(url)
        else:
            out += _newest_long_videos(url, videos)
        if len(out) >= videos:
            break
    return list(dict.fromkeys(out))[:videos]


def _is_single_video(url: str) -> bool:
    """A link to one video (not a channel page)."""
    return bool(
        re.search(r"youtube\.com/(watch|live/)|youtu\.be/|twitch\.tv/videos/|drive\.google\.com/file|\.mp4($|\?)", url)
    )


def _newest_long_videos(channel_url: str, n: int) -> list[str]:
    """Newest videos ≥ 20 min of a YouTube / Twitch channel (one flat listing request)."""
    from samclips.services.indexer.collect import _ydl

    if "twitch.tv/" in channel_url:
        name = channel_url.rstrip("/").split("twitch.tv/")[1].split("/")[0]
        listing = f"https://www.twitch.tv/{name}/videos?filter=archives&sort=time"
    elif "youtube.com/" in channel_url:
        listing = channel_url.rstrip("/").removesuffix("/videos").removesuffix("/streams") + "/streams"
    else:
        return []
    try:
        with _ydl({"extract_flat": True, "playlistend": 12}) as ydl:
            info = ydl.extract_info(listing, download=False)
    except Exception as exc:  # channel without a streams tab, private, rate-limited …
        log.warning("Could not list %s: %s", listing, exc)
        return []
    urls = []
    for e in info.get("entries") or []:
        if not e or not e.get("url"):
            continue
        if e.get("live_status") == "is_live":
            continue  # still live: the live recorder handles that
        if e.get("duration") and e["duration"] < MIN_FOOTAGE_SEC:
            continue
        urls.append(e["url"])
        if len(urls) >= n:
            break
    return urls


def _creator_name(s, slug: str | None) -> str | None:  # noqa: ANN001 - Session
    if not slug:
        return None
    row = s.query(Creator).filter(Creator.slug == slug).first()
    return row.name if row else None


# ---------------------------------------------------------------- used by the clip pipeline


def brief_for_source(options: dict) -> dict | None:
    """The campaign brief for a video made for a campaign (options.campaign_id), else None."""
    cid = options.get("campaign_id")
    if not cid:
        return None
    with session_scope() as s:
        c = s.get(Campaign, int(cid))
        return dict(c.brief) if c and c.brief else None


def rules_block(brief: dict) -> str:
    """The campaign's rules as a section of Claude's moment-finding prompt."""
    lines = [f"## CAMPAIGN RULES — every clip MUST follow these\n{brief.get('summary', '')}"]
    for item in brief.get("must_do") or []:
        lines.append(f"- DO: {item}")
    for item in brief.get("must_not") or []:
        lines.append(f"- DON'T: {item}")
    return "\n".join(lines)


def clip_length(brief: dict, min_sec: float, max_sec: float) -> tuple[float, float]:
    """The campaign's clip length limits win over the style's (only when the brief states them)."""
    lo = float(brief["min_clip_sec"]) if brief.get("min_clip_sec") else min_sec
    hi = float(brief["max_clip_sec"]) if brief.get("max_clip_sec") else max_sec
    return (lo, hi) if lo < hi else (min_sec, max_sec)


def apply_to_pick(pick, brief: dict, creator_name: str | None) -> None:  # noqa: ANN001 - MomentPick
    """
    Make the post text satisfy the rules, whatever Claude wrote:
      * every required #tag / @mention in the hashtags (without '#', like Claude's) or caption
      * the creator's name in the caption (most clipping rules ask for it)
      * the required disclosure (e.g. "#ad") at the end of the caption
    """
    tags = [t.strip() for t in brief.get("required_tags") or [] if t.strip()]
    have = {h.lower().lstrip("#") for h in pick.hashtags}
    for tag in tags:
        if tag.startswith("@"):
            if tag.lower() not in pick.caption.lower():
                pick.caption = f"{pick.caption} {tag}".strip()
        elif tag.lstrip("#").lower() not in have:
            pick.hashtags.insert(0, tag.lstrip("#"))
            have.add(tag.lstrip("#").lower())
    if creator_name and creator_name.lower() not in pick.caption.lower():
        pick.caption = f"{creator_name}: {pick.caption}".strip()
    disclosure = (brief.get("disclosure") or "").strip()
    if disclosure and disclosure.lower() not in pick.caption.lower():
        pick.caption = f"{pick.caption} {disclosure}".strip()
