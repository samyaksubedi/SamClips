"""
services/avatars.py — profile pictures for the Creators pages (cached locally, shown at /avatars/<slug>.jpg).

Where a creator's picture comes from (first that works):
    1. their YouTube channel's avatar — the live channel we record (@IShowSpeed, Kai Cenat Live …),
       or the YouTube handle guessed from the name (@jynxzi). One yt-dlp request per creator, once.
    2. the picture of their best campaign card on the clipping site (usually shows the creator)
    3. nothing → the dashboard shows initials

Creators first seen in campaigns start with (2); `upgrade_to_youtube()` (run after every sync) tries their
YouTube channel once — used only when the channel's name matches the creator, so a guessed handle that
belongs to someone else is skipped. Outcome stored in Creator.avatar_source:
    <channel url> = YouTube picture · "campaign" = not tried yet · "campaign-noyt" = tried, no match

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
        from_campaign = {
            c.slug
            for c in s.scalars(select(Creator).where(Creator.avatar_source.in_(("campaign", "campaign-noyt")))).all()
        }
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
    if youtube_lookups:
        saved += upgrade_to_youtube()
    log.info("Avatars: %d saved", saved)
    return saved


def from_channel(slug: str, channel_url: str) -> bool:
    """
    Picture of a creator from a YouTube channel we KNOW is theirs (the uploader of a pasted video).
    Only when they have no picture yet. True if one was saved.
    """
    target = file_for(slug)
    if target.exists():
        return False
    found = _youtube_channel(channel_url)
    if not found:
        return False
    folder().mkdir(parents=True, exist_ok=True)
    if not _download(found[0], target):
        return False
    with session_scope() as s:
        row = s.scalar(select(Creator).where(Creator.slug == slug))
        if row is not None:
            row.avatar_source = channel_url
    log.info("Picture for %s from %s", slug, channel_url)
    return True


def upgrade_to_youtube() -> int:
    """Swap campaign-poster pictures for the creator's real YouTube channel picture (tried once each)."""
    with session_scope() as s:
        todo = [(c.slug, c.name) for c in s.scalars(select(Creator).where(Creator.avatar_source == "campaign")).all()]
    upgraded = 0
    for slug, name in todo:
        channel = _guess_channel(name)
        found = _youtube_channel(channel)
        ok = bool(found and _same_name(name, found[1]) and _download(found[0], file_for(slug)))
        with session_scope() as s:
            s.scalars(select(Creator).where(Creator.slug == slug)).first().avatar_source = (
                channel if ok else "campaign-noyt"
            )
        upgraded += ok
        log.info("Avatar %s: %s", name, f"YouTube ({found[1]})" if ok else "no matching YouTube channel")
    return upgraded


def _same_name(creator: str, channel_title: str) -> bool:
    """'Kai Cenat' ~ 'Kai Cenat Live' / 'kaicenat' — letters/digits only, either contains the other."""
    a, b = (re.sub(r"[^a-z0-9]", "", x.lower()) for x in (creator, channel_title))
    return bool(a) and bool(b) and (a in b or b in a)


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
    """The channel's avatar URL at SIZE px, or None."""
    found = _youtube_channel(channel_url)
    return found[0] if found else None


def _youtube_channel(channel_url: str) -> tuple[str, str] | None:
    """(avatar URL at SIZE px, channel name) — yt-dlp, one flat request — or None."""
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
            url = re.sub(r"=s\d+.*$", f"=s{SIZE}-c-k-c0x00ffffff-no-rj", t["url"]) if "=s" in t["url"] else t["url"]
            return url, info.get("channel") or info.get("uploader") or info.get("title") or ""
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
