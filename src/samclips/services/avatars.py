"""
services/avatars.py — profile pictures for the Creators pages (cached locally, shown at /avatars/<slug>.jpg).

Where a creator's picture comes from (first that works):
    1. their YouTube channel's avatar — the live channel we record (@IShowSpeed, Kai Cenat Live …),
       or the YouTube handle guessed from the name (@jynxzi). One yt-dlp request per creator, once.
    2. the picture of their best campaign card on the clipping site (usually shows the creator)
    3. nothing → the dashboard shows initials

Pictures are downloaded once (≈ 20–60 KB each) and only refreshed with `refresh=True`.
"""

import logging
import re

import httpx
from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator, LiveChannel, Source

log = logging.getLogger(__name__)

SIZE = 176  # px — YouTube avatars come as "=s900-…"; we ask for a small square


def folder():  # noqa: ANN201 - Path
    """<data>/avatars/"""
    return paths.data_dir() / "avatars"


def file_for(slug: str):  # noqa: ANN201 - Path
    return folder() / f"{slug}.jpg"


def sync(refresh: bool = False, youtube_lookups: bool = True) -> int:
    """Fetch missing creator pictures. Returns how many were saved."""
    folder().mkdir(parents=True, exist_ok=True)
    with session_scope() as s:
        creators = [(c.slug, c.name) for c in s.scalars(select(Creator)).all()]
        # pictures taken from a campaign card follow that card: refreshed every scan (a local copy, no download)
        from_campaign = {c.slug for c in s.scalars(select(Creator).where(Creator.avatar_source == "campaign")).all()}
        # YouTube lookups only for creators we actually clip (light on YouTube); others use a campaign picture
        clipped = {x for x in s.scalars(select(Source.creator_slug).where(Source.creator_slug.is_not(None))).all()}
        live = {
            (c.creator or "").lower(): c.url for c in s.scalars(select(LiveChannel)).all() if c.platform == "youtube"
        }
        live_by_handle = {c.handle.lower().lstrip("@"): c.url for c in s.scalars(select(LiveChannel)).all()
                          if c.platform == "youtube"}  # fmt: skip
    saved = 0
    for slug, name in creators:
        if file_for(slug).exists() and not refresh:
            if slug in from_campaign:
                _refresh_from_campaign(slug)
            continue
        url, source = None, None
        if youtube_lookups and slug in clipped:
            channel = live.get(slug) or live_by_handle.get(slug.replace("-", "")) or _guess_channel(name)
            url = _youtube_avatar(channel) if channel else None
            source = channel if url else None
        if not url:
            from samclips.services.scout import pictures

            url, source = _campaign_picture(slug), "campaign"
            copy = pictures._saved(url) if url else None
            if copy:  # our saved copy of the campaign picture (the site's link may have expired)
                file_for(slug).write_bytes(copy.read_bytes())
        else:
            copy = None
        if copy or (url and _download(url, file_for(slug))):
            with session_scope() as s:
                row = s.scalars(select(Creator).where(Creator.slug == slug)).first()
                row.avatar_source = source
            saved += 1
    log.info("Avatars: %d saved", saved)
    return saved


def _refresh_from_campaign(slug: str) -> None:
    """Re-copy the creator's picture from their best campaign's saved card picture (if it changed)."""
    from samclips.services.scout import pictures

    url = _campaign_picture(slug)
    copy = pictures._saved(url) if url else None
    if copy and copy.read_bytes() != file_for(slug).read_bytes():
        file_for(slug).write_bytes(copy.read_bytes())


def _guess_channel(name: str) -> str:
    """Most streamers use their name as YouTube handle: 'Jynxzi' → youtube.com/@jynxzi."""
    return f"https://www.youtube.com/@{re.sub(r'[^A-Za-z0-9_.-]', '', name)}"


def _youtube_avatar(channel_url: str) -> str | None:
    """The channel's avatar URL (yt-dlp, one flat request) at SIZE px, or None."""
    from samclips.services.indexer.collect import _ydl

    try:
        with _ydl({"extract_flat": True, "playlistend": 1}) as ydl:
            info = ydl.extract_info(channel_url, download=False)
    except Exception as exc:  # no such channel / rate limited → next source
        log.debug("No YouTube avatar for %s: %s", channel_url, exc)
        return None
    for t in info.get("thumbnails") or []:
        if "avatar" in str(t.get("id")) and t.get("url"):
            # Google image URLs end with size options ("=s900-c-k…") → ask for a small square
            return re.sub(r"=s\d+.*$", f"=s{SIZE}-c-k-c0x00ffffff-no-rj", t["url"]) if "=s" in t["url"] else t["url"]
    return None


def _campaign_picture(slug: str) -> str | None:
    """The picture of the creator's best campaign card."""
    with session_scope() as s:
        return s.scalar(
            select(Campaign.image_url)
            .where(Campaign.creator_slug == slug, Campaign.image_url.is_not(None))
            .order_by(Campaign.score.desc())
            .limit(1)
        )


def _download(url: str, target) -> bool:  # noqa: ANN001 - Path
    try:
        resp = httpx.get(url, timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/"):
            target.write_bytes(resp.content)
            return True
    except httpx.HTTPError as exc:
        log.debug("Picture download failed %s: %s", url, exc)
    return False
