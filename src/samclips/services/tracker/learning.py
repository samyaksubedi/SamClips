"""
tracker/learning.py — the Learning Loop: what our OWN posts teach us (PLAN Phase 6h → moments).

Two outputs:
    performance_notes(creator)   text for Claude's moment-finding prompt (pipeline._playbook_for):
                                 hooks of our most-viewed posts ("do more like these") and of
                                 the ones that flopped ("avoid"), for this creator when possible
    insights()                   numbers for the dashboard's Stats page: approval rate, reject
                                 reasons, average views per detector / clip length / creator

Only posts at least MIN_AGE old count (a 2-hour-old post's views say nothing yet).
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from samclips.core.db import session_scope
from samclips.core.models import Clip, Moment, Post, Source

MIN_AGE = timedelta(hours=24)  # views settle a bit after the first day
NOTES_EACH = 5  # hooks shown per list in the prompt
MIN_POSTS_FOR_NOTES = 4  # fewer than this → no notes (too little to learn from)
# How a clip was found (Source option "detector") → readable name; none = a normal video / VOD
DETECTOR_NAMES = {"chat": "chat spike", "audio": "audio spike", "sweep": "Claude sweep"}


@dataclass
class PostedClip:
    """One posted clip with what we know about how it did."""

    post_id: int
    clip_id: int
    platform: str
    views: int
    hook: str
    creator: str | None
    detector: str | None
    duration: float
    posted_at: datetime


def _posted(creator: str | None = None) -> list[PostedClip]:
    """Posted clips old enough to judge, with their views (one row per post)."""
    from samclips.services.pipeline import load_options

    cutoff = (datetime.now(UTC) - MIN_AGE).replace(tzinfo=None)
    with session_scope() as s:
        q = (
            select(
                Post.id,
                Clip.id,
                Post.platform,
                Post.views,
                Moment.hook,
                Source.creator_slug,
                Source.id,
                Clip.duration_sec,
                Post.posted_at,
            )  # fmt: skip
            .join(Clip, Clip.id == Post.clip_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .join(Source, Source.id == Moment.source_id)
            .where(Post.status == "posted", Post.views.is_not(None), Post.posted_at <= cutoff)
        )
        if creator:
            q = q.where(Source.creator_slug == creator)
        rows = s.execute(q).all()
    detectors: dict[int, str | None] = {}
    out = []
    for pid, cid, platform, views, hook, slug, src_id, dur, posted in rows:
        if src_id not in detectors:  # the detector (chat / audio / sweep) is saved per source
            detectors[src_id] = load_options(src_id).get("detector")
        out.append(PostedClip(pid, cid, platform, views or 0, hook or "", slug, detectors[src_id], dur or 0, posted))
    return out


def performance_notes(creator: str | None) -> str | None:
    """Prompt text: our best and worst posts' hooks (None when there's too little data)."""
    posts = _posted(creator)
    if len(posts) < MIN_POSTS_FOR_NOTES and creator:
        posts = _posted(None)  # too few for this creator → learn from all our posts
    posts = [p for p in posts if p.hook]
    if len(posts) < MIN_POSTS_FOR_NOTES:
        return None
    # Best per clip (a clip posted on 3 platforms counts with its best platform)
    by_clip: dict[int, PostedClip] = {}
    for p in posts:
        if p.clip_id not in by_clip or p.views > by_clip[p.clip_id].views:
            by_clip[p.clip_id] = p
    ranked = sorted(by_clip.values(), key=lambda p: p.views, reverse=True)
    if len(ranked) < MIN_POSTS_FOR_NOTES:
        return None
    half = max(1, min(NOTES_EACH, len(ranked) // 2))
    best, worst = ranked[:half], ranked[-half:]
    lines = ["## OUR OWN POSTS — real views (do more like the top ones, avoid what flopped)"]
    lines += [f"- TOP: “{p.hook}” — {p.views:,} views ({p.platform}, {p.duration:.0f}s)" for p in best]
    lines += [f"- FLOP: “{p.hook}” — {p.views:,} views ({p.platform}, {p.duration:.0f}s)" for p in worst]
    return "\n".join(lines)


def _bucket(seconds: float) -> str:
    """Clip length bucket for the 'views by length' table."""
    if seconds < 20:
        return "< 20 s"
    if seconds < 35:
        return "20–35 s"
    if seconds < 50:
        return "35–50 s"
    return "50 s +"


def _avg_by(posts: list[PostedClip], key) -> list[dict]:  # noqa: ANN001 - key: PostedClip → str
    """[{name, posts, avg_views}] grouped by `key`, best average first."""
    groups: dict[str, list[int]] = defaultdict(list)
    for p in posts:
        groups[key(p) or "unknown"].append(p.views)
    rows = [{"name": k, "posts": len(v), "avg_views": round(sum(v) / len(v))} for k, v in groups.items()]
    return sorted(rows, key=lambda r: r["avg_views"], reverse=True)


def insights() -> dict:
    """Numbers for the Stats page (see module docstring)."""
    with session_scope() as s:
        statuses = Counter(s.scalars(select(Clip.status)).all())
        from samclips.services.pipeline import BULK_REJECT_REASON

        reasons = Counter(
            r or "no reason given"
            for r in s.scalars(select(Clip.reject_reason).where(Clip.status == "rejected"))
            if r != BULK_REJECT_REASON  # a bulk clean-up isn't a real rejection
        )
    # Bulk clean-ups were never judged → left out of the approval rate
    with session_scope() as s:
        cleared = s.scalar(select(func.count(Clip.id)).where(Clip.reject_reason == BULK_REJECT_REASON)) or 0
    reviewed = statuses.get("approved", 0) + statuses.get("rejected", 0) - cleared
    posts = _posted()
    return {
        "clips": dict(statuses),
        "approval_rate": round(statuses.get("approved", 0) / reviewed, 3) if reviewed else None,
        "reject_reasons": [{"reason": k, "count": v} for k, v in reasons.most_common()],
        "by_detector": _avg_by(posts, lambda p: DETECTOR_NAMES.get(p.detector or "", "video / VOD")),
        "by_length": _avg_by(posts, lambda p: _bucket(p.duration)),
        "by_creator": _avg_by(posts, lambda p: p.creator),
        "by_platform": _avg_by(posts, lambda p: p.platform),
        "judged_posts": len(posts),
    }
