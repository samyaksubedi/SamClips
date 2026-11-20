"""
posting/publisher.py — publish scheduled posts when their time comes (PLAN Phase 6d–f).

    queue_due()        (worker, every minute) scheduled posts whose time has come → `publish_post` jobs
    publish(post_id)   run the platform's poster: Instagram (browser) · YouTube (API → Studio fallback)

Results:
    posted     link saved, Telegram "✅ Posted"  (next: auto-submit to the campaign, PLAN 6g)
    dry_run    setting posting_dry_run=true: everything filled in, stopped before Share/Publish,
               screenshot to Telegram — nothing is published
    failed     reason saved + Telegram; a logged-out account is marked so nothing else posts to it
"""

import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.jobs import enqueue, job_handler
from samclips.core.models import Account, Channel, Clip, Moment, Post
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify, notify_photo
from samclips.services.posting import instagram, youtube
from samclips.services.posting.instagram import DryRun, PostError

log = logging.getLogger(__name__)


def queue_due() -> int:
    """Due scheduled posts → publish jobs (status 'posting' so they're never queued twice)."""
    now = datetime.now(UTC).replace(tzinfo=None)
    with session_scope() as s:
        due = s.scalars(select(Post).where(Post.status == "scheduled", Post.scheduled_at <= now)).all()
        for p in due:
            p.status = "posting"
        ids = [p.id for p in due]
    for pid in ids:
        enqueue("publish_post", {"post_id": pid}, priority=18, max_attempts=1)
    return len(ids)


@job_handler("publish_post")
def publish_job(payload: dict) -> None:
    publish(int(payload["post_id"]))


def publish(post_id: int, dry_run: bool | None = None) -> str | None:
    """Publish one post now. Returns its URL (None for a dry run / failure)."""
    dry = get_settings().posting_dry_run if dry_run is None else dry_run
    with session_scope() as s:
        post = s.get(Post, post_id)
        acc = s.get(Account, post.account_id)
        channel = s.get(Channel, acc.channel_id)
        clip = s.get(Clip, post.clip_id)
        m = s.get(Moment, clip.moment_id)
        job = {
            "platform": post.platform, "handle": acc.handle, "channel": channel.slug, "video": Path(clip.file_path),
            "caption": post.caption, "title": m.title or m.hook, "tags": list(m.hashtags or []), "clip_id": clip.id,
        }  # fmt: skip
        post.status = "posting"
    try:
        if not job["video"].exists():
            raise PostError("the clip's video file is missing")
        if job["platform"] == "instagram":
            url = instagram.post_reel(job["channel"], job["handle"], job["video"], job["caption"], dry_run=dry)
        elif job["platform"] == "youtube":
            url = youtube.upload(job["channel"], job["video"], job["title"], job["caption"], job["tags"], dry_run=dry)
        else:
            raise PostError(f"posting to {job['platform']} isn't built yet")
    except DryRun as d:
        _finish(post_id, "dry_run", error="dry run — nothing published")
        caption = messages.build(
            "🧪", f"Dry run · {job['platform']} {job['handle']}",
            facts=[("🎬", f"Clip #{job['clip_id']}"), ("✋", "Stopped before the final Share/Publish click")],
            note="Turn posting on with SAMCLIPS_POSTING_DRY_RUN=false when this looks right.",
        )  # fmt: skip
        if d.screenshot.suffix == ".png" and d.screenshot.exists():
            notify_photo(d.screenshot, caption)
        else:
            notify(caption)
        return None
    except Exception as exc:
        reason = str(exc)[:500]
        _finish(post_id, "failed", error=reason, logged_out="logged out" in reason)
        notify(messages.build("❌", f"Post failed · {job['platform']} {job['handle']}",
                              facts=[("🎬", f"Clip #{job['clip_id']}"), ("💬", reason[:250])]))  # fmt: skip
        log.exception("Post #%d failed", post_id)
        return None
    _finish(post_id, "posted", url=url)
    # Made for a campaign → submit the link right away (Content Rewards: within 30 min)
    from samclips.services.posting import submitter

    submitter.queue(post_id)
    notify(messages.build("✅", f"Posted · {job['platform']} {job['handle']}",
                          facts=[("🎬", f"Clip #{job['clip_id']}")], link=("Open post", url)))  # fmt: skip
    return url


def _finish(
    post_id: int, status: str, *, url: str | None = None, error: str | None = None, logged_out: bool = False
) -> None:
    with session_scope() as s:
        post = s.get(Post, post_id)
        post.status, post.post_url, post.error = status, url, error
        if status == "posted":
            post.posted_at = datetime.now(UTC)
        if logged_out:
            s.get(Account, post.account_id).status = "logged_out"
