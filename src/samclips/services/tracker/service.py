"""
tracker/service.py — keep every posted clip's numbers fresh (PLAN Phase 6h).

    schedule_if_due()     (worker, every minute) posts whose numbers are due → one `track_posts` job
    track_due()           the job: read each due post (tracker/stats.py), save the reading
    track_post(post_id)   one post now (CLI `samclips track run --post N`)

How often a post is read (fresh posts change fast, old ones barely):
    first 6 hours   every 30 min      (early views decide if a Short takes off)
    up to 3 days    every 3 hours
    up to 30 days   once a day
    older           never (campaigns pay on the first weeks)

Each reading updates Post.views/likes/comments and adds a PostStat row (history for charts and
the daily summary's "views in the last 24 h").
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.jobs import enqueue, job_handler
from samclips.core.models import Account, Channel, Job, Post, PostStat
from samclips.services.tracker import stats

log = logging.getLogger(__name__)

# (post age up to, read again after) — see module docstring
SCHEDULE = [
    (timedelta(hours=6), timedelta(minutes=30)),
    (timedelta(days=3), timedelta(hours=3)),
    (timedelta(days=30), timedelta(days=1)),
]
MAX_PER_RUN = 40  # posts read in one job (spaced out; the rest come next run)


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite gives naive datetimes back → treat them as UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def interval_for(age: timedelta) -> timedelta | None:
    """How long to wait between two readings of a post this old (None = stop tracking it)."""
    for max_age, every in SCHEDULE:
        if age <= max_age:
            return every
    return None


def is_due(posted_at: datetime | None, stats_at: datetime | None, now: datetime) -> bool:
    """True when a post should be read now."""
    posted_at, stats_at = _utc(posted_at), _utc(stats_at)
    if posted_at is None:
        return False
    every = interval_for(now - posted_at)
    if every is None:
        return False
    return stats_at is None or now - stats_at >= every


def due_posts(now: datetime | None = None) -> list[int]:
    """Ids of posted posts whose numbers should be read now (oldest reading first)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = s.execute(
            select(Post.id, Post.posted_at, Post.stats_at).where(Post.status == "posted", Post.post_url.is_not(None))
        ).all()
    due = [(_utc(st) or datetime.min.replace(tzinfo=UTC), pid) for pid, pa, st in rows if is_due(pa, st, now)]
    return [pid for _, pid in sorted(due)][:MAX_PER_RUN]


def schedule_if_due() -> bool:
    """Queue one `track_posts` job when posts are due and none is already waiting."""
    if not due_posts():
        return False
    with session_scope() as s:
        waiting = s.scalar(
            select(Job.id).where(Job.type == "track_posts", Job.status.in_(("queued", "running"))).limit(1)
        )
    if waiting:
        return False
    enqueue("track_posts", {}, priority=3, max_attempts=1)
    return True


@job_handler("track_posts")
def track_job(_payload: dict) -> None:
    track_due()


def track_due() -> int:
    """Read every due post; returns how many readings worked."""
    ok = 0
    for pid in due_posts():
        if track_post(pid):
            ok += 1
    # Fresh numbers → any account whose newest posts suddenly get ~0 views (shadow-ban sign) is braked
    if ok:
        from samclips.services.posting import limits

        try:
            limits.check_all_reach()
        except Exception:  # never lose a tracker run over the check
            log.exception("Reach check failed")
    return ok


def track_post(post_id: int) -> bool:
    """Read one post's numbers now and save them. False (error saved on the post) if it failed."""
    with session_scope() as s:
        post = s.get(Post, post_id)
        if post is None or not post.post_url:
            return False
        acc = s.get(Account, post.account_id)
        channel = s.get(Channel, acc.channel_id) if acc else None
        platform, url, slug = post.platform, post.post_url, channel.slug if channel else None
    now = datetime.now(UTC)
    try:
        numbers = stats.fetch(platform, url, channel=slug)
    except Exception as exc:
        # Keep the old numbers; mark the try so a broken post isn't retried every minute
        with session_scope() as s:
            post = s.get(Post, post_id)
            post.stats_at, post.stats_error = now, str(exc)[:500]
        log.warning("Post #%d: couldn't read its numbers: %s", post_id, exc)
        return False
    with session_scope() as s:
        post = s.get(Post, post_id)
        post.views, post.likes, post.comments = numbers.views, numbers.likes, numbers.comments
        post.stats_at, post.stats_error = now, None
        s.add(PostStat(post_id=post_id, views=numbers.views, likes=numbers.likes, comments=numbers.comments,
                       taken_at=now))  # fmt: skip
    log.info("Post #%d (%s): %d views", post_id, platform, numbers.views)
    return True


def views_gained(since: datetime, until: datetime | None = None) -> int:
    """Views all posts gained between `since` and `until` (from the reading history)."""
    until = until or datetime.now(UTC)
    since_n, until_n = since.replace(tzinfo=None), until.replace(tzinfo=None)  # stored naive (UTC)
    with session_scope() as s:
        rows = s.execute(
            select(PostStat.post_id, PostStat.views, PostStat.taken_at)
            .where(PostStat.taken_at <= until_n)
            .order_by(PostStat.taken_at)
        ).all()
    # Per post: the last reading before `since` (0 if the post is newer) vs the last reading overall
    before: dict[int, int] = {}
    latest: dict[int, int] = {}
    for pid, views, taken in rows:
        if taken.replace(tzinfo=None) <= since_n:
            before[pid] = views
        latest[pid] = views
    return sum(max(0, v - before.get(pid, 0)) for pid, v in latest.items())
