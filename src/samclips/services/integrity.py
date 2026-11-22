"""
services/integrity.py — find (and fix) records that contradict each other (`samclips check [--fix]`).

Things a crash, a restart, an older version of the app or a manual clean-up can leave behind:

    stuck_posts          posts left 'posting' / 'rescheduling' with no job working on them
    orphan_schedules     scheduled posts of clips that aren't approved (any more)
    unscheduled_clips    approved clips with no post at all (approved while nothing could be scheduled)
    old_submissions      submissions in states older versions used ('limit', 'manual' past the window)
    stuck_clips          clips 'rendering' for over an hour with no render job
    stuck_sources        videos mid-download / mid-transcript with no job working on them
    posts_without_link   live posts whose link was never found (reported — needs the browser)

check(fix=False) → list of findings (what, how many, ids); fix=True also repairs what's safe to repair.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Clip, Job, Post, Source, Submission

log = logging.getLogger(__name__)

SUBMIT_WINDOW_MIN = 30


def _job_targets(s, job_type: str, key: str) -> set[int]:  # noqa: ANN001 - Session
    """Ids that queued / running jobs of `job_type` work on (payload[key])."""
    jobs = s.scalars(select(Job).where(Job.type == job_type, Job.status.in_(("queued", "running")))).all()
    return {int((j.payload or {}).get(key) or 0) for j in jobs}


def check(fix: bool = False) -> list[dict]:
    """Every inconsistency found: {"what", "count", "ids", "fixed"} (fixed = repaired now)."""
    from samclips.services.posting import scheduler

    found: list[dict] = []
    now = datetime.now(UTC)

    def note(what: str, ids: list[int], fixed: bool) -> None:
        if ids:
            found.append({"what": what, "count": len(ids), "ids": ids[:30], "fixed": fixed and fix})

    with session_scope() as s:
        # --- Posts nobody is working on ---
        publishing = _job_targets(s, "publish_post", "post_id")
        stuck = [p for p in s.scalars(select(Post).where(Post.status.in_(("posting", "rescheduling")))).all()
                 if p.id not in publishing]  # fmt: skip
        if fix:
            for p in stuck:
                # Back in the queue; an upload that was cut off keeps attempt_at → checked before re-posting
                if p.status == "posting" and p.attempt_at is None:
                    p.attempt_at = p.scheduled_at
                p.status = "scheduled"
        note("posts stuck 'posting' / 'rescheduling' with no job → back in the schedule", [p.id for p in stuck], True)

        # --- Scheduled posts of clips that aren't approved ---
        orphans = s.execute(
            select(Post.id).join(Clip, Clip.id == Post.clip_id)
            .where(Post.status == "scheduled", Clip.status != "approved")
        ).scalars().all()  # fmt: skip
        if fix:
            for pid in orphans:
                post = s.get(Post, pid)
                post.status, post.error = "cancelled", "clip isn't approved"
        note("scheduled posts of clips that aren't approved → cancelled", list(orphans), True)

        # --- Approved clips with no post at all ---
        with_posts = set(s.scalars(select(Post.clip_id)).all())
        unscheduled = [c.id for c in s.scalars(select(Clip).where(Clip.status == "approved")).all()
                       if c.id not in with_posts]  # fmt: skip

        # --- Submissions in old / dead-end states ---
        old_limit = s.scalars(select(Submission).where(Submission.status == "limit")).all()
        if fix:
            for sub in old_limit:
                sub.status = "not_submitted"
        note("submissions in the old 'limit' state → 'not_submitted'", [x.id for x in old_limit], True)
        manual_past = []
        for sub in s.scalars(select(Submission).where(Submission.status.in_(("manual", "pending")))).all():
            post = s.get(Post, sub.post_id)
            posted = post.posted_at.replace(tzinfo=UTC) if post and post.posted_at else None
            if posted and now - posted > timedelta(minutes=SUBMIT_WINDOW_MIN):
                manual_past.append(sub)
        if fix:
            for sub in manual_past:
                sub.status = "missed"
        note("'submit by hand' submissions past the 30-min window → 'missed'", [x.id for x in manual_past], True)

        # --- Clips / videos stuck mid-way ---
        rendering = _job_targets(s, "render_moment", "moment_id") | _job_targets(s, "rerender_clip", "clip_id")
        stuck_clips = [c for c in s.scalars(select(Clip).where(Clip.status == "rendering")).all()
                       if c.id not in rendering and c.moment_id not in rendering
                       and (c.created_at.replace(tzinfo=UTC) if c.created_at.tzinfo is None else c.created_at)
                       < now - timedelta(hours=1)]  # fmt: skip
        if fix:
            for c in stuck_clips:
                c.status, c.error = "failed", "render was cut off (no job working on it)"
        note("clips stuck 'rendering' for over an hour → failed", [c.id for c in stuck_clips], True)
        working = _job_targets(s, "process_source", "source_id")
        mid = ("queued", "downloading", "transcribing", "finding_moments", "rendering")
        stuck_sources = [x.id for x in s.scalars(select(Source).where(Source.status.in_(mid))).all()
                         if x.id not in working]  # fmt: skip
        note("videos mid-way with no job working on them (re-run them from the Videos page)", stuck_sources, False)

        # --- Live posts with no link (needs the browser: TikTok Studio / YouTube by title) ---
        no_link = s.scalars(select(Post.id).where(Post.status == "posted", Post.post_url.is_(None))).all()
        note("live posts whose link was never found", list(no_link), False)

    # Approved but never scheduled → schedule now (outside the session above)
    if fix and unscheduled:
        for cid in unscheduled:
            try:
                scheduler.on_approved(cid)
            except Exception:  # noqa: BLE001 - report, don't stop the check
                log.exception("Couldn't schedule clip #%d", cid)
    note("approved clips with no posts → scheduled", unscheduled, True)
    if fix and any(f["fixed"] for f in found):
        scheduler.reschedule_all()  # everything changed → one clean 10–15 min spacing
    return found

