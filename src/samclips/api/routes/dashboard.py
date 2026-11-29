"""
api/routes/dashboard.py — JSON API for the React dashboard (web/).

    GET  /api/overview            numbers for the stat tiles
    GET  /api/stats/daily         clips + Claude calls per day (charts)
    GET  /api/stats/layouts       seconds per layout across rendered clips (segmented bar)
    GET  /api/sources             recent videos and their pipeline status
    POST /api/sources             add a video (queued for the worker)
    GET  /api/clips               clips for the review queue (filter by status)
    POST /api/clips/{id}/approve  approve
    POST /api/clips/{id}/reject   reject with a reason
    POST /api/clips/{id}/rerender queue a re-render (worker)
    GET  /api/jobs                job queue
    GET  /api/templates           style layers + playbooks

Routes stay thin: they read the DB / files and call services; no business logic here.
"""

import json
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from samclips import paths
from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.core.db import session_scope
from samclips.core.models import ClaudeCall, Clip, Job, Moment, Source
from samclips.services.scout import pictures
from samclips.services.styles import store

router = APIRouter(prefix="/api")

# Pipeline states that mean "still working on it"
_ACTIVE = ("queued", "downloading", "transcribing", "finding_moments", "rendering")


def _media_url(file_path: str | None) -> str | None:
    """C:\\SamClipsData\\clips\\12\\clip.mp4 → /media/12/clip.mp4 (served by the app)."""
    if not file_path:
        return None
    try:
        rel = Path(file_path).resolve().relative_to(paths.clips_dir().resolve())
    except ValueError:
        return None
    # ?v=<file time>: a re-render writes the SAME path, so without this the browser keeps
    # playing its cached old video (new captions "didn't change")
    try:
        version = f"?v={int(Path(file_path).stat().st_mtime)}"
    except OSError:
        version = ""
    return "/media/" + rel.as_posix() + version


def _thumb_url(clip_id: int, file_path: str | None) -> str | None:
    """
    Poster image for a clip card: a small JPG of the frame at 1.5 s, made once and cached
    next to the clip (the renderer deletes it on re-render, so it never goes stale).
    """
    if not file_path or not Path(file_path).exists():
        return None
    thumb = paths.clip_dir(clip_id) / "thumb.jpg"
    if not thumb.exists():
        try:
            ffmpeg.run_ffmpeg(
                ["-ss", "1.5", "-i", file_path, "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", str(thumb)]
            )
        except ffmpeg.FFmpegError:
            return None
    # ?v=<mtime> makes the browser fetch the new picture after a re-render
    return f"/media/{clip_id}/thumb.jpg?v={int(thumb.stat().st_mtime)}"


def _clip_layout(clip_id: int) -> dict:
    """layout.json written by the renderer (layouts used, facecam, cold open), or {}."""
    path = paths.clip_dir(clip_id) / "layout.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"layouts": data.get("layouts", {}), "cold_open": data.get("cold_open") is not None}


# ---------------------------------------------------------------- overview + stats


def _really_recording(folder: str) -> bool:
    """A session is really recording only if a video piece was written in the last 2 minutes
    (a killed watcher leaves sessions marked "recording" until its next start)."""
    return any(time.time() - seg.stat().st_mtime < 120 for seg in Path(folder).glob("seg_*.ts"))


def _active_live(s) -> dict[int, int]:  # noqa: ANN001 - Session
    """{session id: channel id} of the sessions that are really recording right now."""
    from samclips.core.models import LiveSession

    rows = s.scalars(select(LiveSession).where(LiveSession.status == "recording")).all()
    return {r.id: r.channel_id for r in rows if _really_recording(r.folder)}


@router.get("/overview")
def overview() -> dict:
    """Counts for the dashboard header tiles."""
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        # Clip counts by review status
        by_status = dict(s.execute(select(Clip.status, func.count()).group_by(Clip.status)).all())
        active = s.scalar(select(func.count()).select_from(Source).where(Source.status.in_(_ACTIVE))) or 0
        queued_jobs = s.scalar(select(func.count()).select_from(Job).where(Job.status.in_(("queued", "running")))) or 0
        # Claude usage today (calls + equivalent API cost reported by Claude Code)
        calls_today = s.scalar(select(func.count()).select_from(ClaudeCall).where(ClaudeCall.created_at >= today)) or 0
        cost_today = s.scalar(select(func.sum(ClaudeCall.cost_usd)).where(ClaudeCall.created_at >= today)) or 0.0
        from samclips.core.models import Post

        recording = len(_active_live(s))
        posted = s.scalar(select(func.count(Post.id)).where(Post.status == "posted")) or 0
    disk = shutil.disk_usage(paths.data_dir())
    return {
        "pending_review": by_status.get("pending_review", 0),
        "approved": by_status.get("approved", 0),
        "rejected": by_status.get("rejected", 0),
        "failed": by_status.get("failed", 0),
        "rendering": by_status.get("rendering", 0),
        "videos_processing": active,
        "jobs_waiting": queued_jobs,
        "claude_calls_today": calls_today,
        "claude_cost_today": round(float(cost_today), 2),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "disk_total_gb": round(disk.total / 1e9, 1),
        # Sidebar status card
        "dry_run": get_settings().posting_dry_run,
        "recording": recording,
        "posted_total": posted,
    }


@router.get("/setup")
def setup_steps() -> list[dict]:
    """
    The Home page's "Finish setting up" checklist, from the real state of the app:
    Telegram, a channel with accounts, YouTube API, logged-in bot browsers, clipping sites, a joined
    campaign, real posting. Each step: key, label, hint, done, action (where to go / what to run).
    """
    from samclips.core.models import Account, Campaign, Channel
    from samclips.services.posting import youtube

    settings = get_settings()
    with session_scope() as s:
        channel = s.scalars(select(Channel)).first()
        accounts = s.scalars(select(Account)).all() if channel else []
        joined = s.scalar(select(func.count(Campaign.id)).where(Campaign.joined_at.is_not(None))) or 0
    slug = channel.slug if channel else None
    browser = lambda name: (paths.browser_dir(name) / "Default").exists()  # noqa: E731 - logged in once
    platforms = {a.platform for a in accounts}
    return [
        {"key": "telegram", "label": "Connect Telegram", "hint": "Alerts + clip previews on the phone",
         "done": bool(settings.telegram_bot_token and settings.telegram_chat_id), "action": "samclips telegram setup"},
        {"key": "channel", "label": "Create your channel", "hint": "Your clip accounts (YT, IG, TikTok)",
         "done": bool(channel and accounts), "action": "/posting"},
        # Optional: YouTube Shorts upload through YouTube Studio in the channel browser without it
        {"key": "youtube", "label": "Connect the YouTube API", "optional": True,
         "hint": "Not needed — Shorts already upload through YouTube Studio in the channel browser",
         "done": bool(slug and "youtube" in platforms and youtube._token_file(slug).exists()),
         "action": f"samclips youtube connect {slug or '<channel>'}"},
        {"key": "browser", "label": "Log in to YouTube + Instagram + TikTok (channel browser)",
         "hint": "Posts Shorts from YouTube Studio, Reels from instagram.com and videos from TikTok Studio",
         "done": bool(slug and browser(slug)), "action": f"samclips browser login {slug or '<channel>'}"},
        {"key": "hub", "label": "Log in to your clipping sites", "hint": "Scout + auto-submit use the hub browser",
         "done": browser("hub"), "action": "samclips browser login hub"},
        {"key": "join", "label": "Join your first campaign", "hint": "Tap Join on a campaign (needed for auto-submit)",
         "done": joined > 0, "action": "/campaigns"},
        {"key": "live", "label": "Turn on real posting", "hint": "Dry run fills everything in but never publishes",
         "done": not settings.posting_dry_run, "action": "SAMCLIPS_POSTING_DRY_RUN=false in .env"},
    ]  # fmt: skip


@router.get("/stats/daily")
def stats_daily(days: int = 14) -> list[dict]:
    """One row per day (oldest first): clips created and Claude calls."""
    days = max(1, min(days, 90))
    start = (datetime.now(UTC) - timedelta(days=days - 1)).date()
    rows = {(start + timedelta(days=i)).isoformat(): {"clips": 0, "claude_calls": 0} for i in range(days)}
    with session_scope() as s:
        # SQLite date() turns the stored timestamp into YYYY-MM-DD
        for day, n in s.execute(
            select(func.date(Clip.created_at), func.count())
            .where(func.date(Clip.created_at) >= start.isoformat())
            .group_by(func.date(Clip.created_at))
        ).all():
            if day in rows:
                rows[day]["clips"] = n
        for day, n in s.execute(
            select(func.date(ClaudeCall.created_at), func.count())
            .where(func.date(ClaudeCall.created_at) >= start.isoformat())
            .group_by(func.date(ClaudeCall.created_at))
        ).all():
            if day in rows:
                rows[day]["claude_calls"] = n
    return [{"day": day, **values} for day, values in rows.items()]


@router.get("/stats/layouts")
def stats_layouts() -> list[dict]:
    """Total seconds per layout over all rendered clips (biggest first)."""
    totals: dict[str, float] = {}
    with session_scope() as s:
        clip_ids = s.scalars(select(Clip.id).where(Clip.file_path.is_not(None))).all()
    for clip_id in clip_ids:
        for layout, seconds in _clip_layout(clip_id).get("layouts", {}).items():
            totals[layout] = totals.get(layout, 0.0) + float(seconds)
    return [{"layout": k, "seconds": round(v, 1)} for k, v in sorted(totals.items(), key=lambda kv: -kv[1])]


# ---------------------------------------------------------------- sources


class NewSource(BaseModel):
    """Body of POST /api/sources."""

    url: str = Field(min_length=3)
    # None = automatic (1 clip per ~6 min of video, 2–25, only clips scoring ≥ the cutoff)
    count: int | None = Field(default=None, ge=1, le=50)
    language: str | None = None
    niche: str | None = None
    creator: str | None = None
    # Also ask YouTube's Ask (Gemini) for moments (YouTube links only); None = the app setting
    gemini: bool | None = None
    # Make the clips for this (joined) campaign: its rules, caption tags — and its logo (PLAN L)
    campaign_id: int | None = None


@router.get("/sources")
def list_sources(limit: int = 50, creator: str | None = None) -> list[dict]:
    """Recent videos with status and clip counts (optionally only one creator's)."""
    from samclips.services.pipeline import load_options

    with session_scope() as s:
        query = select(Source).order_by(Source.id.desc())
        if creator:
            query = query.where(Source.creator_slug == creator)
        rows = s.scalars(query.limit(limit)).all()
        result = []
        for r in rows:
            clip_count = s.scalar(
                select(func.count())
                .select_from(Clip)
                .join(Moment, Clip.moment_id == Moment.id)
                .where(Moment.source_id == r.id)
            )
            result.append(
                {
                    "id": r.id,
                    "title": r.title or r.url,
                    "url": r.url,
                    "kind": r.kind,
                    "status": r.status,
                    "error": r.error,
                    "duration_sec": r.duration_sec,
                    "clips": clip_count or 0,
                    "options": load_options(r.id),
                    "created_at": r.created_at.isoformat(),
                }
            )
    return result


@router.post("/sources")
def add_source(body: NewSource) -> dict:
    """Queue a new video for the worker (`samclips worker` must be running)."""
    from samclips.services.pipeline import queue_source

    source_id, job_id = queue_source(
        body.url.strip(),
        body.count,
        {"language": body.language, "niche": body.niche, "creator": body.creator, "gemini": body.gemini,
         "campaign_id": body.campaign_id},  # fmt: skip
    )
    return {"source_id": source_id, "job_id": job_id}


@router.get("/sources/{source_id}/candidates")
def candidates(source_id: int) -> list[dict]:
    """
    Every moment Claude found in a video, best first — rendered ones show their clip,
    the rest are saved candidates that can be rendered with one click.
    """
    with session_scope() as s:
        if s.get(Source, source_id) is None:
            raise HTTPException(404, f"Source {source_id} not found")
        moments = s.scalars(select(Moment).where(Moment.source_id == source_id).order_by(Moment.score.desc())).all()
        return [
            {
                "id": m.id,
                "start": m.start_sec,
                "end": m.end_sec,
                "hook": m.hook,
                "title": m.title,
                "reason": m.reason,
                "score": m.score,
                "cold_open": m.teaser_start is not None,
                # The newest clip made from this moment (None = still just a candidate)
                "clip": ({"id": m.clips[-1].id, "status": m.clips[-1].status} if m.clips else None),
            }
            for m in moments
        ]


@router.post("/moments/{moment_id}/render")
def render_moment(moment_id: int) -> dict:
    """Turn a saved candidate into a clip (queued for the worker)."""
    from samclips.core.jobs import enqueue

    with session_scope() as s:
        if s.get(Moment, moment_id) is None:
            raise HTTPException(404, f"Moment {moment_id} not found")
    return {"job_id": enqueue("render_moment", {"moment_id": moment_id}, priority=15)}


# ---------------------------------------------------------------- clips


class RejectBody(BaseModel):
    """Body of POST /api/clips/{id}/reject."""

    reason: str = ""


@router.get("/clips")
def list_clips(status: str = "pending_review", limit: int = 200, creator: str | None = None) -> list[dict]:
    """Clips with everything the review card shows (optionally only one creator's)."""
    with session_scope() as s:
        query = (
            select(Clip, Moment, Source)
            .join(Moment, Clip.moment_id == Moment.id)
            .join(Source, Moment.source_id == Source.id)
            .order_by(Clip.id.desc())
        )
        if status != "all":
            query = query.where(Clip.status == status)
        if creator:
            query = query.where(Source.creator_slug == creator)
        rows = s.execute(query.limit(limit)).all()
        clips = [
            {
                "id": c.id,
                "status": c.status,
                "duration": c.duration_sec,
                "error": c.error,
                "reject_reason": c.reject_reason,
                "url": _media_url(c.file_path),
                "file_path": c.file_path,
                "template": c.template_name,
                "hook": m.hook,
                "title": m.title,
                "caption": m.caption,
                "hashtags": m.hashtags or [],
                "reason": m.reason,
                "score": m.score,
                "picked_by": m.picked_by,  # claude / gemini / heuristic
                "start": m.start_sec,
                "end": m.end_sec,
                "source_id": src.id,
                "source_title": src.title or src.url,
                "created_at": c.created_at.isoformat(),
            }
            for c, m, src in rows
        ]
    # Add renderer details (layout.json) + poster thumbnail, outside the DB session
    from samclips.services.pipeline import load_options

    for clip in clips:
        clip.update(_clip_layout(clip["id"]))
        # Which live detector found it (chat / audio / sweep); None for normal videos
        clip["detector"] = load_options(clip["source_id"]).get("detector")
        clip["thumb"] = _thumb_url(clip["id"], clip.pop("file_path"))
    return clips


def _set_status(clip_id: int, status: str, reason: str | None = None) -> None:
    """Update one clip's review status (404 if it doesn't exist)."""
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, f"Clip {clip_id} not found")
        clip.status, clip.reject_reason = status, reason


@router.post("/clips/{clip_id}/approve")
def approve(clip_id: int) -> dict:
    """Approve a clip → schedule it on the channel (or ask which channel on Telegram)."""
    from samclips.services.notify import messages, review_bot
    from samclips.services.notify.telegram import notify
    from samclips.services.posting import scheduler

    _set_status(clip_id, "approved")
    posts = scheduler.on_approved(clip_id)
    if posts is None:  # several channels → the choice is made on Telegram
        notify(messages.build("📤", f"Clip #{clip_id} approved — which channel?"),
               buttons=review_bot._channel_buttons(clip_id)["inline_keyboard"])  # fmt: skip
    elif posts:
        notify(messages.scheduled(clip_id, posts))
    return {"ok": True, "scheduled": len([p for p in posts or [] if p.status == "scheduled"])}


@router.post("/clips/{clip_id}/reject")
def reject(clip_id: int, body: RejectBody) -> dict:
    """Reject a clip; the reason goes into Claude's prompt for this creator's next videos ("avoid similar")."""
    _set_status(clip_id, "rejected", body.reason.strip() or None)
    return {"ok": True}


@router.post("/clips/{clip_id}/rerender")
def rerender(clip_id: int) -> dict:
    """Queue a re-render with the current style (done by the worker)."""
    from samclips.core.jobs import enqueue

    with session_scope() as s:
        if s.get(Clip, clip_id) is None:
            raise HTTPException(404, f"Clip {clip_id} not found")
    return {"job_id": enqueue("rerender_clip", {"clip_id": clip_id}, priority=20)}


# ---------------------------------------------------------------- live (Phase 5)


class NewChannel(BaseModel):
    """Body of POST /api/live/channels."""

    url: str = Field(min_length=3)
    niche: str | None = None
    creator: str | None = None
    language: str | None = None


@router.get("/live/channels")
def live_channels() -> list[dict]:
    """The watchlist (the loop itself runs in `samclips live run`)."""
    from samclips.core.models import LiveChannel

    with session_scope() as s:
        active = set(_active_live(s).values())
        return [
            {
                "id": r.id,
                "url": r.url,
                "platform": r.platform,
                "handle": r.handle,
                "niche": r.niche,
                "creator": r.creator,
                "language": r.language,
                "enabled": r.enabled,
                # stale "recording" (watcher stopped) shows as idle
                "status": "idle" if r.status == "recording" and r.id not in active else r.status,
                "last_checked": r.last_checked.isoformat() if r.last_checked else None,
            }
            for r in s.scalars(select(LiveChannel).order_by(LiveChannel.id)).all()
        ]


@router.post("/live/channels")
def live_add(body: NewChannel) -> dict:
    """Add (or re-enable) a channel on the watchlist."""
    from samclips.services.live.watcher import add_channel

    try:
        return {
            "id": add_channel(
                body.url, niche=body.niche or None, creator=body.creator or None, language=body.language or None
            )
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/live/channels/{channel_id}/toggle")
def live_toggle(channel_id: int) -> dict:
    """Pause / resume watching a channel."""
    from samclips.core.models import LiveChannel

    with session_scope() as s:
        row = s.get(LiveChannel, channel_id)
        if row is None:
            raise HTTPException(404, "Channel not found")
        row.enabled = not row.enabled
        return {"enabled": row.enabled}


@router.get("/live/sessions")
def live_sessions(limit: int = 30) -> list[dict]:
    """Recent recordings with chat/spike/clip counts and the top spikes."""
    from samclips.core.models import LiveChannel, LiveSession

    with session_scope() as s:
        rows = s.scalars(select(LiveSession).order_by(LiveSession.id.desc()).limit(limit)).all()
        active = _active_live(s)
        result = []
        for r in rows:
            ch = s.get(LiveChannel, r.channel_id)
            spikes_file = Path(r.folder) / "spikes.json"
            top = []
            if spikes_file.exists():
                data = json.loads(spikes_file.read_text(encoding="utf-8"))
                top = sorted(data, key=lambda x: -x["score"])[:5]
            result.append(
                {
                    "id": r.id,
                    "channel": ch.handle if ch else "?",
                    "platform": ch.platform if ch else "?",
                    "title": r.title,
                    # stale "recording" (watcher stopped mid-stream) shows as stopped
                    "status": "stopped" if r.status == "recording" and r.id not in active else r.status,
                    "started_at": r.started_at.isoformat(),
                    "ended_at": r.ended_at.isoformat() if r.ended_at else None,
                    "chat_messages": r.chat_messages,
                    "spikes": r.spikes,
                    "clips_queued": r.clips_queued,
                    "top_spikes": top,
                }
            )
        return result


# ---------------------------------------------------------------- jobs + templates


@router.get("/jobs")
def list_jobs(limit: int = 50) -> list[dict]:
    """Latest jobs, newest first."""
    with session_scope() as s:
        rows = s.scalars(select(Job).order_by(Job.id.desc()).limit(limit)).all()
        return [
            {
                "id": j.id,
                "type": j.type,
                "payload": j.payload,
                "status": j.status,
                "attempts": j.attempts,
                "max_attempts": j.max_attempts,
                # Only the last line of a traceback is useful in a table
                "error": (j.error or "").strip().splitlines()[-1] if j.error else None,
                "created_at": j.created_at.isoformat(),
                "run_after": j.run_after.isoformat(),
            }
            for j in rows
        ]


@router.get("/templates")
def templates() -> dict:
    """Available style layers (built-in + yours) and which have a Viral Index playbook."""
    from samclips.services.indexer.service import playbook_path

    layers = store.list_layers()
    result = {}
    for kind, names in layers.items():
        result[kind] = [
            {
                "name": n,
                "file": str(store.layer_path(kind, n) or ""),
                "learned": str(store.user_dir()) in str(store.layer_path(kind, n) or ""),
                "playbook": playbook_path(kind, n).read_text(encoding="utf-8")
                if playbook_path(kind, n).exists()
                else None,
            }
            for n in names
        ]
    return result


# ---------------------------------------------------------------- Campaign Scout (Phase 4)


def _campaign_dict(c) -> dict:  # noqa: ANN001 - Campaign row
    """One campaign as the dashboard shows it (list cards + campaign page)."""
    from samclips.services.scout.sites import BY_KEY

    return {
        "id": c.id,
        "site": c.site,
        "site_name": BY_KEY[c.site].name if c.site in BY_KEY else c.site,
        "fee": BY_KEY[c.site].fee if c.site in BY_KEY else 0,
        "title": c.title,
        "creator": c.creator,
        "creator_slug": c.creator_slug,
        "organizer": c.organizer,
        "kind": c.kind,
        "pay_model": c.pay_model,
        "rate_per_1k": c.rate_per_1k,
        "pool_usd": c.pool_usd,
        "budget_usd": c.budget_usd,
        "spent_usd": c.spent_usd,
        "clippers": c.clippers,
        "description": c.description,
        "launched_at": c.launched_at.isoformat() if c.launched_at else None,
        "platforms": c.platforms or [],
        "tags": c.tags or [],
        "status": c.status,
        "url": c.url,
        "image": pictures.local_url(c.image_url),
        "age_text": c.age_text,
        "score": c.score,
        "score_why": c.score_why,
        "joined": c.joined_at is not None,
        "has_rules": bool(c.brief),
        "first_seen": c.first_seen.isoformat(),
        "last_seen": c.last_seen.isoformat(),
    }


@router.get("/campaigns/mine")
def my_campaigns() -> list[dict]:
    """
    The campaigns you JOINED (the Campaigns page — Discover shows the rest), each with its progress
    (scout.service.joined(), shared with Telegram /campaigns). Declared before /campaigns/{id} so
    "mine" isn't read as an id.
    """
    from samclips.services.scout import service as scout

    return [{**_campaign_dict(c), **extra} for c, extra in scout.joined()]


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: int) -> dict:
    """One campaign + its rules (brief) for the campaign page."""
    from samclips.core.models import Campaign

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise HTTPException(404, f"Campaign {campaign_id} not found")
        return {**_campaign_dict(c), "brief": c.brief, "brief_at": c.brief_at.isoformat() if c.brief_at else None}


@router.get("/campaigns")
def list_campaigns(
    limit: int = 400, site: str | None = None, creator: str | None = None, sort: str = "score"
) -> list[dict]:
    """Listed campaigns (gambling hidden): best fit first, or `sort` = new | quiet | crowded | budget | pay."""
    from samclips.services.scout import service as scout

    return [_campaign_dict(c) for c in scout.top(min(limit, 1000), site, creator, sort)]


@router.post("/campaigns/scan")
def scan_campaigns() -> dict:
    """Queue a Campaign Scout scan now (the worker runs it in the `hub` bot browser)."""
    from samclips.core.jobs import enqueue

    return {"job_id": enqueue("scout_campaigns", {}, priority=5)}


# ---------------------------------------------------------------- Creators (Phase 3b)


def _creator_posts(s, slug: str) -> dict:  # noqa: ANN001 - Session
    """How many of this creator's clips went live, and their views (latest tracker readings)."""
    from samclips.core.models import Post

    posted, views = s.execute(
        select(func.count(Post.id), func.coalesce(func.sum(Post.views), 0))
        .join(Clip, Clip.id == Post.clip_id)
        .join(Moment, Moment.id == Clip.moment_id)
        .join(Source, Source.id == Moment.source_id)
        .where(Source.creator_slug == slug, Post.status == "posted")
    ).one()
    return {"posted": int(posted or 0), "views": int(views or 0)}


def _creator_stats(s, slug: str) -> dict:  # noqa: ANN001 - Session
    """Clip counts by status, sources, campaigns and top reject reasons for one creator."""
    from samclips.core.models import Campaign

    by_status = dict(
        s.execute(
            select(Clip.status, func.count(Clip.id))
            .join(Moment, Clip.moment_id == Moment.id)
            .join(Source, Moment.source_id == Source.id)
            .where(Source.creator_slug == slug)
            .group_by(Clip.status)
        ).all()
    )
    # Clips cleared in bulk (review backlog clean-up) were never judged → not "rejected" in the numbers
    from samclips.services.pipeline import BULK_REJECT_REASON

    cleared = s.scalar(
        select(func.count(Clip.id))
        .join(Moment, Clip.moment_id == Moment.id)
        .join(Source, Moment.source_id == Source.id)
        .where(Source.creator_slug == slug, Clip.status == "rejected", Clip.reject_reason == BULK_REJECT_REASON)
    ) or 0
    rejected = by_status.get("rejected", 0) - cleared
    reviewed = by_status.get("approved", 0) + rejected
    reasons = s.execute(
        select(Clip.reject_reason, func.count(Clip.id))
        .join(Moment, Clip.moment_id == Moment.id)
        .join(Source, Moment.source_id == Source.id)
        .where(Source.creator_slug == slug, Clip.status == "rejected", Clip.reject_reason.is_not(None),
               Clip.reject_reason != BULK_REJECT_REASON)
        .group_by(Clip.reject_reason)
        .order_by(func.count(Clip.id).desc())
        .limit(5)
    ).all()
    camps = s.scalars(
        select(Campaign)
        .where(Campaign.creator_slug == slug, Campaign.status != "gone", Campaign.gambling.is_(False),
               Campaign.left_at.is_(None))  # left campaigns are gone for us
        .order_by(Campaign.score.desc())
    ).all()
    best = camps[0] if camps else None
    return {
        "clips": sum(v for k, v in by_status.items() if k not in ("failed", "skipped", "rendering")),
        "pending": by_status.get("pending_review", 0),
        "approved": by_status.get("approved", 0),
        "rejected": rejected,
        "cleared": cleared,  # bulk clean-up — not counted as rejected
        # Per status, for the Clips tab's counts (rejected here = ALL rejected, as the tab lists them)
        "by_status": {k: v for k, v in by_status.items()},
        "approval_rate": round(by_status.get("approved", 0) / reviewed, 3) if reviewed else None,
        "videos": s.scalar(select(func.count(Source.id)).where(Source.creator_slug == slug)) or 0,
        "campaigns": len(camps),
        "best_campaign": (
            {
                "title": best.title,
                "pay": f"${best.pool_usd:,.0f} pool"
                if best.pay_model == "pool" and best.pool_usd
                else (f"${best.rate_per_1k:g}/1K" if best.rate_per_1k else ""),
                "score": best.score,
                "image": pictures.local_url(best.image_url),
            }
            if best
            else None
        ),
        "reject_reasons": [{"reason": r, "count": n} for r, n in reasons],
        # Posts that went live + their latest view counts (tracker)
        **_creator_posts(s, slug),
    }


def _avatar_url(slug: str) -> str | None:
    """/avatars/<slug>.jpg if the picture was fetched (services/avatars.py), else None (initials)."""
    from samclips.services import avatars

    f = avatars.file_for(slug)
    return f"/avatars/{slug}.jpg?v={int(f.stat().st_mtime)}" if f.exists() else None


@router.get("/creators")
def list_creators() -> list[dict]:
    """Every creator with their stats; `mine` = we have videos/clips of them (else: from campaigns)."""
    from samclips.core.models import Creator

    with session_scope() as s:
        out = []
        for c in s.scalars(select(Creator).order_by(Creator.name)).all():
            stats = _creator_stats(s, c.slug)
            out.append({"slug": c.slug, "name": c.name, "niche": c.niche, "aliases": c.aliases or [],
                        "mine": stats["videos"] > 0, "avatar": _avatar_url(c.slug),
                        "live_alerts": c.live_alerts is not False, **stats})  # fmt: skip
    # Mine first (most clips), then campaign-only creators by their best campaign
    out.sort(key=lambda c: (not c["mine"], -c["clips"], -((c["best_campaign"] or {}).get("score") or 0)))
    return out


@router.get("/creators/{slug}")
def get_creator(slug: str) -> dict:
    """One creator with stats (the tabs load campaigns / clips / videos separately)."""
    from samclips.core.models import Creator

    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        if c is None:
            raise HTTPException(404, f"Creator {slug} not found")
        stats = _creator_stats(s, slug)
        return {"slug": c.slug, "name": c.name, "niche": c.niche, "aliases": c.aliases or [],
                "mine": stats["videos"] > 0, "avatar": _avatar_url(c.slug),
                "live_alerts": c.live_alerts is not False, "stream_channels": c.stream_channels or [],
                **stats}  # fmt: skip


class AlertsBody(BaseModel):
    """Body of PUT /api/creators/{slug}/alerts."""

    on: bool


@router.put("/creators/{slug}/alerts")
def set_creator_alerts(slug: str, body: AlertsBody) -> dict:
    """Live alerts for this creator on/off (same switch as Telegram /alerts)."""
    from samclips.services.live import campaign_watch

    if not campaign_watch.set_alerts(slug, body.on):
        raise HTTPException(404, f"Creator {slug} not found")
    return {"slug": slug, "live_alerts": body.on}


class NotesBody(BaseModel):
    """Body of PUT /api/creators/{slug}/playbook."""

    notes: str = ""


@router.get("/creators/{slug}/playbook")
def creator_playbook(slug: str) -> dict:
    """The Creator Playbook: what works for this creator (PLAN F) + your own notes."""
    from samclips.services import playbook

    return playbook.view(slug)


@router.put("/creators/{slug}/playbook")
def set_creator_notes(slug: str, body: NotesBody) -> dict:
    """Save your notes for this creator (sent to Claude with every video of them)."""
    from samclips.services import playbook

    try:
        playbook.set_notes(slug, body.notes)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return playbook.view(slug)


class ViralLinkBody(BaseModel):
    """Body of POST /api/creators/{slug}/viral."""

    url: str


@router.get("/creators/{slug}/viral")
def viral_examples(slug: str) -> dict:
    """Viral examples you handed in + the creator's viral signature (PLAN H)."""
    from samclips.services import viral

    try:
        return {"examples": viral.examples(slug), "signature": viral.saved_signature(slug),
                "text": viral.signature_text(slug)}  # fmt: skip
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/creators/{slug}/viral")
def add_viral_link(slug: str, body: ViralLinkBody) -> dict:
    """Add a viral clip by link (downloaded + measured by the worker)."""
    from samclips.services import viral

    try:
        return viral.add_link(slug, body.url.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/creators/{slug}/viral/upload")
def add_viral_file(slug: str, file: UploadFile = File(...)) -> dict:
    """Add a viral clip from a file on your computer."""
    import tempfile

    from samclips.services import viral

    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False, dir=paths.tmp_dir()) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = Path(tmp.name)
    try:
        return viral.add_file(slug, tmp_path, file.filename or "")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)


@router.delete("/creators/{slug}/viral/{name}")
def remove_viral(slug: str, name: str) -> dict:
    """Delete one viral example (the signature is rebuilt without it)."""
    from samclips.services import viral

    try:
        viral.remove(slug, name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/creators/{slug}/playbook/rebuild")
def rebuild_creator_playbook(slug: str) -> dict:
    """Rebuild the playbook now (normally weekly)."""
    from samclips.services import playbook

    playbook.build(slug)
    return playbook.view(slug)


class ChannelsBody(BaseModel):
    """Body of PUT /api/campaigns/{id}/channels."""

    slugs: list[str] = []


@router.get("/campaigns/{campaign_id}/channels")
def campaign_channels(campaign_id: int) -> dict:
    """The campaign's pinned channels + every channel to pick from (PLAN scaling C)."""
    from samclips.core.models import Campaign, Channel

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise HTTPException(404, "Campaign not found")
        enabled = s.scalars(select(Channel).where(Channel.enabled.is_(True)).order_by(Channel.id)).all()
        options = [{"slug": ch.slug, "name": ch.name, "niche": ch.niche} for ch in enabled]
        return {"pinned": list(c.channel_slugs or []), "channels": options}


@router.put("/campaigns/{campaign_id}/channels")
def set_campaign_channels(campaign_id: int, body: ChannelsBody) -> dict:
    """Pin the campaign to these channels (empty = automatic: by niche, the one with most room)."""
    from samclips.core.models import Campaign, Channel

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise HTTPException(404, "Campaign not found")
        known = set(s.scalars(select(Channel.slug)).all())
        unknown = [x for x in body.slugs if x not in known]
        if unknown:
            raise HTTPException(400, f"Unknown channel(s): {', '.join(unknown)}")
        c.channel_slugs = list(dict.fromkeys(body.slugs)) or None
        return {"pinned": list(c.channel_slugs or [])}


@router.get("/campaigns/{campaign_id}/brief")
def campaign_brief(campaign_id: int) -> dict:
    """The campaign's rules (None until read) + whether we joined it."""
    from samclips.core.models import Campaign

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise HTTPException(404, f"Campaign {campaign_id} not found")
        return {
            "id": c.id,
            "title": c.title,
            "brief": c.brief,
            "brief_at": c.brief_at.isoformat() if c.brief_at else None,
            "joined": c.joined_at is not None,
        }


@router.post("/campaigns/{campaign_id}/{action}")
def campaign_action(campaign_id: int, action: str) -> dict:
    """rules → read the rules · join → join · clips → make clips · leave → leave + forget (all in the worker)."""
    from samclips.core.jobs import enqueue

    if action == "clips":
        # Make clips: find + queue the footage right away (not behind the video the worker is busy with)
        from samclips.services.scout import brief

        brief.make_clips_soon(campaign_id)
        return {"job_id": None}
    jobs = {"rules": "campaign_brief", "join": "campaign_join", "leave": "campaign_leave"}
    if action not in jobs:
        raise HTTPException(404, f"Unknown action {action}")
    return {"job_id": enqueue(jobs[action], {"campaign_id": campaign_id}, priority=15)}


# ---------------------------------------------------------------- Posting (Phase 6)


@router.get("/channels")
def list_channels() -> list[dict]:
    """Channels with their accounts and post counts."""
    from samclips.core.models import Account, Channel, Post
    from samclips.services.posting.audiences import PRESETS

    with session_scope() as s:
        out = []
        for ch in s.scalars(select(Channel).order_by(Channel.id)).all():
            accounts = []
            for a in s.scalars(select(Account).where(Account.channel_id == ch.id)).all():
                counts = dict(
                    s.execute(
                        select(Post.status, func.count(Post.id)).where(Post.account_id == a.id).group_by(Post.status)
                    ).all()
                )
                accounts.append(
                    {
                        "id": a.id,
                        "platform": a.platform,
                        "handle": a.handle,
                        "status": a.status,
                        "scheduled": counts.get("scheduled", 0),
                        "posted": counts.get("posted", 0),
                    }
                )
            out.append(
                {
                    "id": ch.id,
                    "slug": ch.slug,
                    "name": ch.name,
                    "niche": ch.niche,
                    "posts_per_day": ch.posts_per_day,
                    "min_gap_min": ch.min_gap_min,
                    "window": [ch.window_start, ch.window_end],
                    "audience": PRESETS.get(ch.audience or "tier1", PRESETS["tier1"])["label"],
                    "enabled": ch.enabled,
                    "accounts": accounts,
                }
            )
        return out


@router.get("/accounts")
def list_accounts() -> list[dict]:
    """Per account: status, safe pace, today's counter (AI / manual), next slot, reach, brake (PLAN J)."""
    from samclips.services.posting import accounts

    return accounts.overview()


@router.get("/posts")
def list_posts(status: str = "upcoming", creator: str | None = None, limit: int = 200) -> list[dict]:
    """Posts: upcoming (scheduled/posting) · done (posted/failed/blocked/cancelled) · all; optional creator."""
    from samclips.core.models import Account, Post

    groups = {"upcoming": ("scheduled", "posting"), "done": ("posted", "failed", "blocked", "cancelled")}
    with session_scope() as s:
        q = (
            select(Post, Account, Moment, Source)
            .join(Account, Post.account_id == Account.id)
            .join(Clip, Post.clip_id == Clip.id)
            .join(Moment, Clip.moment_id == Moment.id)
            .join(Source, Moment.source_id == Source.id)
        )
        if status in groups:
            q = q.where(Post.status.in_(groups[status]))
        if creator:
            q = q.where(Source.creator_slug == creator)
        order = Post.scheduled_at.asc() if status == "upcoming" else Post.scheduled_at.desc()
        rows = s.execute(q.order_by(order).limit(limit)).all()
        return [
            {
                "id": p.id,
                "clip_id": p.clip_id,
                "platform": p.platform,
                "account": a.handle,
                "status": p.status,
                "scheduled_at": _utc_iso(p.scheduled_at),
                "posted_at": _utc_iso(p.posted_at) if p.posted_at else None,
                "post_url": p.post_url,
                "error": p.error,
                "hook": m.hook,
                "campaign_id": p.campaign_id,
                "creator": src.creator_slug,
                # Tracker numbers (PLAN 6h) — None until the first reading
                "views": p.views,
                "likes": p.likes,
                "comments": p.comments,
                "stats_at": _utc_iso(p.stats_at) if p.stats_at else None,
            }  # fmt: skip
            for p, a, m, src in rows
        ]


@router.post("/posts/{post_id}/cancel")
def cancel_post(post_id: int) -> dict:
    """Cancel a scheduled post."""
    from samclips.services.posting import scheduler

    scheduler.cancel(post_id)
    return {"ok": True}


def _utc_iso(dt: datetime) -> str:
    """DB times are naive UTC → ISO with 'Z' so the browser shows local time correctly."""
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat()


@router.get("/live/discover")
def live_discover(query: str = "gta 6") -> list[dict]:
    """Who's live right now (YouTube search, cached 5 min), campaign creators first."""
    from samclips.services.live import discover

    return [st.to_dict() for st in discover.find(query)]


@router.post("/live/discover/{channel_id}/record")
def live_discover_record(channel_id: str) -> dict:
    """Add a discovered live channel to the watchlist."""
    from samclips.services.live import discover

    return {"id": discover.record(channel_id)}
