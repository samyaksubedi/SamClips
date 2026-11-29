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

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator

log = logging.getLogger(__name__)

class AlreadyQueued(ValueError):
    """Make clips tapped again: the campaign's newest footage is already queued or clipped."""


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
        platforms = ", ".join(c.platforms or [])
    # A campaign that takes none of our platforms (e.g. X only) → clips could never be submitted
    from samclips.services.posting.scheduler import usable_campaign

    if not usable_campaign(campaign_id):
        raise ValueError(f"This campaign only accepts {platforms} — SamClips posts to YouTube, Instagram, TikTok")
    # Videos already queued / clipped for this campaign aren't queued twice (a double tap, or tapped
    # again while the first ones are still in the queue) — look a bit further back for new ones instead
    have = _campaign_urls(campaign_id)
    found = footage_urls(brief.get("source_videos") or [], videos + len(have))
    if not found:
        raise ValueError("No footage links found in the campaign's rules")
    urls = [u for u in found if u not in have][:videos]
    if not urls:
        raise AlreadyQueued(f"Its newest footage ({len(have)} video(s)) is already queued or clipped")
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


def _campaign_urls(campaign_id: int) -> set[str]:
    """Links of the videos already made (or being made) for this campaign — not failed / skipped ones."""
    from samclips.core.models import Source
    from samclips.services.pipeline import load_options

    with session_scope() as s:
        rows = s.execute(select(Source.id, Source.url, Source.status)).all()
    return {
        url for sid, url, status in rows
        if status not in ("failed", "skipped") and int(load_options(sid).get("campaign_id") or 0) == campaign_id
    }  # fmt: skip


def footage_urls(links: list[str], videos: int) -> list[str]:
    """
    Turn the brief's footage links into concrete video URLs (newest first, up to `videos`).
    Rules that link specific videos (a VOD, a stream) mean THOSE videos — e.g. "clip only from Ben's
    Puffco stream" + his channel link: the channel's other streams would be off-limits footage.
    So channels are only used when the rules link no single video at all.
    """
    urls = [raw if raw.startswith("http") else f"https://{raw.lstrip('/')}" for raw in links]
    # A shared Drive folder = the campaign's footage pack → each video in it counts as a single video
    from samclips.services.ingest import service as ingest

    expanded: list[str] = []
    for u in urls:
        if ingest.is_drive_folder(u):
            try:
                expanded += ingest.drive_folder_videos(u)
            except Exception as exc:  # private / not shared → skip it, the other links may work
                log.warning("Could not list Drive folder %s: %s", u, exc)
        else:
            expanded.append(u)
    urls = expanded
    singles = [u for u in urls if _is_single_video(u)]
    if singles:
        return list(dict.fromkeys(singles))[:videos]
    out: list[str] = []
    for url in urls:
        out += _newest_long_videos(url, videos)
        if len(out) >= videos:
            break
    return list(dict.fromkeys(out))[:videos]


def _is_single_video(url: str) -> bool:
    """A link to one video (not a channel page)."""
    return bool(
        re.search(
            r"youtube\.com/(watch|live/)|youtu\.be/|twitch\.tv/videos/|drive\.google\.com/file|\.mp4($|\?)"
            # Kick VODs, X / TikTok / Instagram posts (yt-dlp downloads all of them)
            r"|kick\.com/(video/|[^/]+/videos/)|(x|twitter)\.com/[^/]+/status/|tiktok\.com/@[^/]+/video/"
            r"|instagram\.com/(reel|reels|p)/",
            url,
        )
    )


def _newest_long_videos(channel_url: str, n: int) -> list[str]:
    """Newest videos ≥ 20 min of a YouTube / Twitch channel (one flat listing request)."""
    from samclips.services.indexer.collect import _ydl

    if "twitch.tv/" in channel_url:
        name = channel_url.rstrip("/").split("twitch.tv/")[1].split("/")[0]
        listings = [f"https://www.twitch.tv/{name}/videos?filter=archives&sort=time"]
    elif "youtube.com/" in channel_url:
        # Any channel link (…/@name/live, /featured, /videos, /streams) → the channel itself:
        # its Live tab (past streams) first, then its Videos tab (channels that upload VODs there)
        m = re.search(r"youtube\.com/(@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)", channel_url)
        if not m:
            return []
        base = f"https://www.youtube.com/{m.group(1)}"
        listings = [f"{base}/streams", f"{base}/videos"]
    else:
        return []
    entries: list = []
    for listing in listings:
        try:
            with _ydl({"extract_flat": True, "playlistend": 12}) as ydl:
                info = ydl.extract_info(listing, download=False)
        except Exception as exc:  # channel without a streams tab, private, rate-limited …
            log.warning("Could not list %s: %s", listing, exc)
            continue
        # Past streams / videos only: a stream that's live (the live recorder's job) or only SCHEDULED
        # ("This live event will begin in 4 hours" — Dylan Page's Live tab, 2026-11-22) can't be downloaded
        entries = [
            e for e in info.get("entries") or []
            if e and e.get("url") and e.get("live_status") not in ("is_live", "is_upcoming")
        ]  # fmt: skip
        if entries:
            break
    urls = []
    for e in entries:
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


def creator_name_for(options: dict) -> str | None:
    """
    The creator name a campaign clip's caption must mention: the campaign's creator (its display
    name, e.g. "Kai Cenat"), else the name the video was queued with. Live cuts are queued with the
    channel handle ("kaicenat"), so the campaign's own creator wins when there is one.
    """
    cid = options.get("campaign_id")
    if cid:
        with session_scope() as s:
            c = s.get(Campaign, int(cid))
            if c:
                name = _creator_name(s, c.creator_slug) or c.creator
                if name:
                    return name
    return options.get("creator_name")


def campaign_for_creator(slug: str | None) -> int | None:
    """
    The joined, still-running campaign of a creator (best score first) — for live recordings.
    Campaigns we can't post anywhere (e.g. X only) are skipped: a recording for them would be wasted.
    """
    from samclips.services.posting.scheduler import usable_campaign

    if not slug:
        return None
    with session_scope() as s:
        ids = s.scalars(
            select(Campaign.id)
            .where(
                Campaign.creator_slug == slug,
                Campaign.joined_at.is_not(None),
                Campaign.status.not_in(("gone", "ended")),
            )
            .order_by(Campaign.score.desc())
        ).all()
    return next((cid for cid in ids if usable_campaign(cid)), None)


def rules_block(brief: dict) -> str:
    """
    The campaign's rules as a section of the AI's moment-finding / posting-text prompts — ALL of
    them (what to clip, length, language, caption, hashtags, title, disclosure, do / don't), so the
    AI writes clips and posting text that already follow the rules. apply_to_pick() then enforces
    the exact ones in code, so nothing depends on the AI remembering.
    """
    lines = [f"## CAMPAIGN RULES — every clip and its posting text MUST follow these\n{brief.get('summary', '')}"]
    if brief.get("min_clip_sec") or brief.get("max_clip_sec"):
        lines.append(f"- Clip length: {brief.get('min_clip_sec') or '?'}–{brief.get('max_clip_sec') or '?'} s")
    if brief.get("language"):
        lines.append(f"- Language: {brief['language']}")
    if brief.get("exact_caption"):
        lines.append(f'- CAPTION must be exactly: "{brief["exact_caption"]}"')
    tags = [t for t in brief.get("required_tags") or [] if t.strip()]
    if tags:
        lines.append(f"- Required in every post: {' '.join(tags)}")
    if brief.get("hashtag_policy") == "only_required":
        lines.append("- HASHTAGS: only the required ones above — no other hashtags")
    elif brief.get("max_hashtags"):
        lines.append(f"- HASHTAGS: at most {int(brief['max_hashtags'])}, required ones first")
    if brief.get("title_tags"):
        lines.append(f"- TITLE must include: {' '.join(brief['title_tags'])}")
    if brief.get("disclosure") and _disclosure_is_text(brief):
        lines.append(f"- Disclosure in the caption: {brief['disclosure']}")
    for item in brief.get("must_do") or []:
        lines.append(f"- DO: {item}")
    for item in brief.get("must_not") or []:
        lines.append(f"- DON'T: {item}")
    return "\n".join(lines)


def _disclosure_is_text(brief: dict) -> bool:
    """A disclosure typed in the caption (#ad) — not a platform toggle like 'paid partnership label'."""
    from samclips.services.scout.brief import disclosure_kind

    kind = brief.get("disclosure_type") or disclosure_kind(brief.get("disclosure") or "")
    return kind == "text"


def clip_length(brief: dict, min_sec: float, max_sec: float) -> tuple[float, float]:
    """The campaign's clip length limits win over the style's (only when the brief states them)."""
    lo = float(brief["min_clip_sec"]) if brief.get("min_clip_sec") else min_sec
    hi = float(brief["max_clip_sec"]) if brief.get("max_clip_sec") else max_sec
    return (lo, hi) if lo < hi else (min_sec, max_sec)


def apply_to_pick(pick, brief: dict, creator_name: str | None) -> None:  # noqa: ANN001 - MomentPick
    """
    Make the post text satisfy the rules, whatever the AI wrote (works on a MomentPick or a saved
    Moment — both have title / caption / hashtags):
      * exact caption → used word for word (the rules' text wins over the AI's)
      * every required #tag / @mention in the hashtags (without '#', like the AI's) or caption
      * the creator's name in the caption (most clipping rules ask for it) — not with an exact caption
      * hashtag policy: only the required ones, or at most N (required ones kept first)
      * tags the rules require in the (YouTube) title
      * a text disclosure (#ad) at the end of the caption; a label one (paid partnership) is a
        platform toggle → never typed into the caption (the post alert reminds the user instead)
    """
    tags = [t.strip() for t in brief.get("required_tags") or [] if t.strip()]
    # Required hashtags; one the AI already wrote keeps the AI's spelling (same tag, any case)
    ai_spelling = {h.lstrip("#").lower(): h.lstrip("#") for h in pick.hashtags or []}
    required = [ai_spelling.get(t.lstrip("#").lower(), t.lstrip("#")) for t in tags if not t.startswith("@")]
    exact = (brief.get("exact_caption") or "").strip()
    caption = exact or (pick.caption or "")
    # --- Hashtags: required ones first, then the AI's own (unless the rules forbid them) ---
    own = [h.lstrip("#") for h in pick.hashtags or [] if h.lstrip("#").lower() not in {r.lower() for r in required}]
    if brief.get("hashtag_policy") == "only_required" and required:
        own = []
    hashtags = required + own
    if brief.get("max_hashtags"):
        hashtags = hashtags[: max(int(brief["max_hashtags"]), len(required))]
    # Hashtags written inside an exact caption are already in the post → don't repeat them below it
    hashtags = [h for h in hashtags if f"#{h.lower()}" not in caption.lower()]
    # --- @mentions go in the caption ---
    for tag in tags:
        if tag.startswith("@") and tag.lower() not in caption.lower():
            caption = f"{caption} {tag}".strip()
    if not exact and creator_name and creator_name.lower() not in caption.lower():
        caption = f"{creator_name}: {caption}".strip()
    disclosure = (brief.get("disclosure") or "").strip()
    if disclosure and _disclosure_is_text(brief) and disclosure.lower() not in caption.lower():
        caption = f"{caption} {disclosure}".strip()
    # --- Title tags (YouTube shows the title, most rules about "in the title" mean it) ---
    title = pick.title or ""
    for tag in brief.get("title_tags") or []:
        if tag.strip() and tag.strip().lower() not in title.lower():
            title = f"{title} {tag.strip()}".strip()
    pick.caption, pick.hashtags, pick.title = caption, hashtags, title[:100]  # new list → saved as changed


def reapply(campaign_id: int) -> int:
    """
    The campaign's rules were (re-)read → re-apply them to its clips that aren't posted yet: their
    moment's title / caption / hashtags and the text of posts still waiting to go out.
    Returns how many clips were updated.
    """
    from samclips.core.models import Clip, Moment, Post, Source
    from samclips.services.pipeline import load_options
    from samclips.services.posting.scheduler import _post_text

    # The campaign's videos: options live in sources/<id>/options.json (not in the database)
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None or not c.brief:
            return 0
        brief = dict(c.brief)
        ids = list(s.scalars(select(Source.id)).all())
    sources = [(sid, opts) for sid in ids if int((opts := load_options(sid)).get("campaign_id") or 0) == campaign_id]
    updated = 0
    with session_scope() as s:
        for sid, opts in sources:
            name = creator_name_for(opts)
            for m in s.scalars(select(Moment).where(Moment.source_id == sid)).all():
                clips = s.scalars(select(Clip).where(Clip.moment_id == m.id)).all()
                posts = [p for cl in clips for p in s.scalars(select(Post).where(Post.clip_id == cl.id)).all()]
                if any(p.status in ("posting", "posted") for p in posts):
                    continue  # already live → its text can't change any more
                apply_to_pick(m, brief, name)
                for p in posts:
                    if p.status == "scheduled":
                        p.caption = _post_text(m)
                updated += 1
    if updated:
        log.info("Campaign #%d rules re-applied to %d clip(s) not posted yet", campaign_id, updated)
    return updated
