"""
studio/post.py — Studio → post, the same flow as automatic clips (PLAN "Scaling safely" I).

    options()                         what the Post panel offers: creators, joined campaigns, channels
    suggest(project, project_dir)     AI caption / title / hashtags from the clip's words (editable)
    add_to_queue(project, …)          the export becomes a normal Source → Moment → Clip (origin
                                      "studio"); approved → the ONE scheduler (same limits, campaign
                                      rules, submit, tracking) — or "send to Review first"

Nothing here posts directly: the shared scheduler decides the slot, so Studio and automatic clips
can never overbook an account (posting/accounts.py counts both).
"""

import logging
import shutil
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.models import Campaign, Channel, Clip, Creator, Moment, Source
from samclips.services import creators
from samclips.services.studio.schemas import Project

log = logging.getLogger(__name__)

# JSON Schema for the AI suggestion
SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "YouTube Shorts title, max 90 characters"},
        "caption": {"type": "string", "description": "post caption, 1–2 short sentences, no hashtags"},
        "hashtags": {"type": "array", "items": {"type": "string"}, "description": "3–6 hashtags without #"},
    },
    "required": ["title", "caption", "hashtags"],
}


def options() -> dict:
    """Creators, joined campaigns (still running) and enabled channels with their platforms."""
    from samclips.core.models import Account
    from samclips.services.scout import logo as logo_scout

    with session_scope() as s:
        people = [{"slug": c.slug, "name": c.name} for c in s.scalars(select(Creator).order_by(Creator.name)).all()]
        camps = [
            {"id": c.id, "title": c.title, "creator_slug": c.creator_slug, "platforms": c.platforms or [],
             "logo": bool(logo_scout.spec(c.brief))}  # a logo campaign: its logo is added for you
            for c in s.scalars(
                select(Campaign)
                .where(Campaign.joined_at.is_not(None), Campaign.left_at.is_(None),
                       Campaign.status.not_in(("gone", "ended")))
                .order_by(Campaign.score.desc())
            ).all()
        ]  # fmt: skip
        chans = []
        for ch in s.scalars(select(Channel).where(Channel.enabled.is_(True)).order_by(Channel.id)).all():
            accs = s.scalars(select(Account).where(Account.channel_id == ch.id)).all()
            usable = sorted({a.platform for a in accs if a.status in ("warming", "active")})
            chans.append({"id": ch.id, "name": ch.name, "niche": ch.niche, "platforms": usable})
    return {"creators": people, "campaigns": camps, "channels": chans}


def _clip_text(project: Project, project_dir: Path) -> str:
    """The words spoken in the used part (captions' words; empty when there's no speech)."""
    from samclips.services.studio import captions

    try:
        return " ".join(w.text for w in captions.caption_words(project, project_dir))[:6000]
    except Exception:  # noqa: BLE001 - no words → the AI works from the name only
        log.warning("No words for the Studio suggestion", exc_info=True)
        return ""


def suggest(project: Project, project_dir: Path, creator_name: str | None = None) -> dict:
    """AI title / caption / hashtags for the clip (Claude, or Codex when Claude is limited)."""
    from samclips.core.claude import ask_json

    words = _clip_text(project, project_dir)
    prompt = (
        "Write the post text for this short vertical clip (TikTok / Reels / Shorts).\n"
        f"Clip name: {project.name}\n"
        + (f"Creator in the clip: {creator_name}\n" if creator_name else "")
        + (f"Hook on screen: {project.headline.text}\n" if project.headline.text else "")
        + f"What is said in it:\n{words or '(no speech)'}\n\n"
        "Say what actually happens (a context headline), not a generic hook. Same language as the speech. "
        "No emoji spam, no clickbait lies."
    )
    out = ask_json(prompt, SUGGEST_SCHEMA, purpose="studio_post_text")
    return {
        "title": str(out.get("title") or "")[:100],
        "caption": str(out.get("caption") or ""),
        "hashtags": [str(h).lstrip("#") for h in out.get("hashtags") or []][:8],
    }


def _creator(slug: str | None, new_name: str | None) -> tuple[str | None, str | None]:
    """(slug, display name): an existing creator, or a new one made right here (same records)."""
    if new_name and new_name.strip():
        slug = creators.ensure(new_name.strip())
    if not slug:
        return None, None
    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        return slug, (c.name if c else slug)


def add_to_queue(
    project: Project,
    file: str,
    *,
    channel_id: int | None,
    platforms: list[str] | None = None,
    creator_slug: str | None = None,
    new_creator: str | None = None,
    campaign_id: int | None = None,
    title: str = "",
    caption: str = "",
    hashtags: list[str] | None = None,
    review_first: bool = False,
) -> dict:
    """
    Turn an exported Studio file into a Clip and (unless review_first) schedule it.
    Returns {"clip_id", "status", "posts": [{platform, status, scheduled_at, error}]}.
    """
    from samclips.core.ffmpeg import probe
    from samclips.services.pipeline import save_options
    from samclips.services.posting import scheduler
    from samclips.services.scout.campaign_clips import apply_to_pick

    video = Path(file)
    if not video.is_file() or video.suffix.lower() != ".mp4":
        raise ValueError("Export the clip first (the .mp4 wasn't found)")
    if not review_first and not channel_id:
        raise ValueError("Pick a channel to post on (or send it to Review first)")
    duration = probe(video).duration
    slug, name = _creator(creator_slug, new_creator)
    with session_scope() as s:
        brief = dict(s.get(Campaign, int(campaign_id)).brief or {}) if campaign_id else {}
        # The export is its own "video": status done (nothing to download / transcribe / pick)
        src = Source(url=f"studio:{project.id}:{video.name}", kind="studio", title=project.name,
                     status="done", duration_sec=duration, clips_wanted=1, creator_slug=slug)  # fmt: skip
        s.add(src)
        s.flush()
        m = Moment(source_id=src.id, start_sec=0.0, end_sec=duration, hook=project.headline.text or title,
                   title=title, caption=caption, hashtags=[h.lstrip("#") for h in hashtags or []],
                   reason="made by hand in Studio", score=100.0, picked_by="studio")  # fmt: skip
        if brief:
            apply_to_pick(m, brief, name)  # campaign rules win: exact caption, required tags, disclosure
        s.add(m)
        s.flush()
        clip = Clip(moment_id=m.id, duration_sec=duration, template_name="studio",
                    status="pending_review" if review_first else "approved")  # fmt: skip
        s.add(clip)
        s.flush()
        clip_id, source_id = clip.id, src.id
        # A copy of the export inside SamClips' clips folder: moving / deleting the Studio export later
        # can't break the post (and the clip cleanup handles it like any other clip)
        folder = paths.clip_dir(clip_id)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "clip.mp4"
        shutil.copy2(video, target)
        clip.file_path = str(target)
    save_options(source_id, {"origin": "studio", "campaign_id": campaign_id, "creator": slug,
                             "studio_project": project.id})  # fmt: skip
    # A logo campaign → its logo burned into the copy, checked on a frame (PLAN L: "Logo campaign" in
    # the Post panel adds the logo for you); can't be added → the clip fails, nothing is scheduled
    from samclips.services.pipeline import apply_logo

    try:
        apply_logo(source_id, target)
    except Exception as exc:
        with session_scope() as s:
            c = s.get(Clip, clip_id)
            c.status, c.error = "failed", str(exc)[:500]
        raise ValueError(f"Logo campaign: {exc}") from exc
    if review_first:
        from samclips.services.notify import review_bot

        review_bot.send_preview_async(clip_id)
        return {"clip_id": clip_id, "status": "pending_review", "posts": []}
    posts = scheduler.schedule_clip(clip_id, int(channel_id), platforms=set(platforms) if platforms else None)
    return {
        "clip_id": clip_id,
        "status": "approved",
        "posts": [
            {"platform": p.platform, "status": p.status, "error": p.error,
             "scheduled_at": p.scheduled_at.isoformat() if p.scheduled_at else None}
            for p in posts
        ],
    }  # fmt: skip
