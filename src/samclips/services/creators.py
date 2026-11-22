"""
services/creators.py — who a video / clip / campaign is about (PLAN Phase 3b, Creators pages).

    ensure("Kai Cenat")                 → "kai-cenat" (created if new, with sensible aliases)
    match("Kai Cenat - $10K GTA 6 Pool") → "kai-cenat"   (any name/alias as a whole word)
    sync()                              → create creators from live channels / styles / strong
                                          campaigns, and fill creator_slug everywhere

Matching is whole-word and longest-alias-first, so "Speed" doesn't match "Speedrun" and
"Kai Cenat" wins over a shorter alias of someone else.
"""

import logging
import re

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator, LiveChannel, Source

log = logging.getLogger(__name__)

# Proper display names for handles we know ("kaicenat" → "Kai Cenat")
KNOWN_NAMES = {"kaicenat": "Kai Cenat", "ishowspeed": "IShowSpeed", "jynxzi": "Jynxzi"}

# Extra aliases for creators we know are written several ways
KNOWN_ALIASES = {
    "ishowspeed": ["ishowspeed", "speed", "i show speed"],
    "kai-cenat": ["kai cenat", "kaicenat", "kai"],
    "jynxzi": ["jynxzi"],
}
# Stream channels we know for sure (the campaign live watch also finds others itself)
KNOWN_CHANNELS = {
    "kai-cenat": ["https://www.twitch.tv/kaicenat"],
    "ishowspeed": ["https://www.youtube.com/@IShowSpeed"],
    "jynxzi": ["https://www.twitch.tv/jynxzi"],
}
MIN_CAMPAIGN_SCORE = 60  # campaigns this strong make their creator appear automatically


def slugify(name: str) -> str:
    """'Kai Cenat' → 'kai-cenat', '@IShowSpeed' → 'ishowspeed'."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower().lstrip("@")).strip("-")[:80]


def _aliases(name: str, slug: str) -> list[str]:
    """Name variants: 'kai cenat', 'kaicenat' (+ known ones)."""
    base = name.lower().lstrip("@").strip()
    out = {base, base.replace(" ", ""), slug.replace("-", " ")}
    out.update(KNOWN_ALIASES.get(slug, []))
    return sorted(a for a in out if len(a) >= 3)


def _compact(text: str) -> str:
    """'Kai Cenat' / 'kaicenat' / '@KaiCenat' → 'kaicenat' (spelling-insensitive identity)."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def ensure(name: str, niche: str | None = None) -> str | None:
    """Slug of the creator called `name`, creating it if needed (None for empty names)."""
    name = (name or "").strip()
    # A raw YouTube channel id ("channel/UC…") is not a name → never a creator of its own
    if name.lower().startswith("channel/") or re.fullmatch(r"UC[\w-]{20,}", name):
        return None
    name = KNOWN_NAMES.get(_compact(name), name)
    slug = slugify(name)
    if not slug:
        return None
    # Same person written differently ("kaicenat" vs "Kai Cenat") → the existing creator
    key = _compact(name)
    for existing_slug, aliases in _alias_table():
        if key in {_compact(a) for a in aliases}:
            return existing_slug
    with session_scope() as s:
        if s.scalar(select(Creator.id).where(Creator.slug == slug)) is None:
            display = name.lstrip("@")
            s.add(Creator(slug=slug, name=display, aliases=_aliases(display, slug), niche=niche))
            log.info("New creator: %s", display)
    return slug


def match(text: str | None) -> str | None:
    """The creator whose name/alias appears in `text` as a whole word (longest alias wins)."""
    if not text:
        return None
    low = text.lower()
    best: tuple[int, str] | None = None
    for slug, aliases in _alias_table():
        for alias in aliases:
            if len(alias) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                if best is None or len(alias) > best[0]:
                    best = (len(alias), slug)
    return best[1] if best else None


def _alias_table() -> list[tuple[str, list[str]]]:
    with session_scope() as s:
        return [(c.slug, list(c.aliases or []) + [c.name.lower()]) for c in s.scalars(select(Creator)).all()]


def _merge_duplicates() -> None:
    """Creators that are the same person spelled differently → one (the nicer name wins)."""
    with session_scope() as s:
        rows = s.scalars(select(Creator).order_by(Creator.id)).all()
        groups: dict[str, list[Creator]] = {}
        for row in rows:
            groups.setdefault(_compact(KNOWN_NAMES.get(_compact(row.name), row.name)), []).append(row)
        for same in groups.values():
            if len(same) < 2:
                continue
            # Keep the one with spaces/capitals in its name ("Kai Cenat" over "kaicenat")
            keep = max(same, key=lambda r: (" " in r.name, any(ch.isupper() for ch in r.name), -r.id))
            for row in same:
                if row is keep:
                    continue
                keep.aliases = sorted({*keep.aliases, *row.aliases, row.name.lower()})
                for model in (Source, Campaign):
                    for item in s.scalars(select(model).where(model.creator_slug == row.slug)).all():
                        item.creator_slug = keep.slug
                log.info("Merged creator %s into %s", row.slug, keep.slug)
                s.delete(row)
        # Known handles get their proper display name
        for row in s.scalars(select(Creator)).all():
            pretty = KNOWN_NAMES.get(_compact(row.name))
            if pretty and row.name != pretty:
                row.name = pretty


def sync() -> dict:
    """
    Create creators from what we already have and link everything to them:
      live channels (their creator style, else the channel handle), creator styles of sources,
      strong open clipping campaigns (score ≥ 60, not gambling).
    """
    from samclips.services.pipeline import load_options

    with session_scope() as s:
        channels = [(c.creator, c.handle, c.niche) for c in s.scalars(select(LiveChannel)).all()]
        campaigns = [
            (c.creator, c.tags, not (c.score_why or "").startswith("fit 0"))
            for c in s.scalars(
                select(Campaign).where(
                    Campaign.kind == "clipping",
                    Campaign.gambling.is_(False),
                    Campaign.status != "gone",
                    Campaign.left_at.is_(None),  # left = gone for us
                    Campaign.score >= MIN_CAMPAIGN_SCORE,
                )
            ).all()
        ]
        source_ids = [x for x in s.scalars(select(Source.id)).all()]
    for creator, handle, niche in channels:
        ensure(creator or handle, niche)
    _merge_duplicates()
    for creator, tags, fits in campaigns:
        # Only creators that match our niches (brands like "Call of Duty" score on pay alone)
        if creator and fits:
            ensure(creator, "gta" if any("gta" in t for t in (tags or [])) else None)

    linked_sources = linked_campaigns = 0
    for sid in source_ids:
        opts = load_options(sid)
        name = opts.get("creator") or opts.get("creator_name")
        with session_scope() as s:
            src = s.get(Source, sid)
            slug = (ensure(name) if name else None) or match(src.title)
            if slug and src.creator_slug != slug:
                src.creator_slug = slug
                linked_sources += 1
    with session_scope() as s:
        for c in s.scalars(select(Campaign)).all():
            slug = match(" ".join(x for x in (c.creator, c.title) if x))
            if slug != c.creator_slug:
                c.creator_slug = slug
                linked_campaigns += 1
    report = {"sources_linked": linked_sources, "campaigns_linked": linked_campaigns}
    log.info("Creators synced: %s", report)
    return report
