"""
posting/budget.py — the clip budget: render only what the accounts can post (PLAN "Scaling safely" D).

Why: 1 clip per 6 min of video (2–25 per video) + up to 8/hour per live stream made 100–200 clips a
day, while 3 warming accounts can safely post ~6. The rest piled up in Review and went stale.

    capacity()            clips all channels can post today (each clip goes to every account of a
                          channel, so a channel takes as many clips as its fastest account posts)
    budget()              capacity × BUDGET_FACTOR — how many unposted clips may be waiting at once
    stock()               clips waiting now: in Review, or approved with posts not out yet
    room(creator)         how many more clips to render now (fair share per creator)
    render_count(...)     the pipeline's question: of `target` wanted, how many to render
    expire_stale()        hourly: Review clips older than 48 h expire (stream clips go stale);
                          campaign clips last until their campaign ends

Claude still finds every moment; the ones not rendered stay saved ("render later" on the dashboard).
A number YOU typed for a video is respected (that's a manual request) — the budget only trims the
automatic count.
"""

import logging
import math
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post, Source

log = logging.getLogger(__name__)

BUDGET_FACTOR = 1.5  # waiting clips may be 1.5× what can post today (some get rejected in Review)
EXPIRE_AFTER = timedelta(hours=48)  # a Review clip nobody approved by then is stale
WAITING_POSTS = ("scheduled", "posting")


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite gives naive datetimes back → UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def capacity(now: datetime | None = None) -> int:
    """Clips all enabled channels can post today (a clip goes to each of a channel's accounts)."""
    from samclips.services.posting import limits

    now = now or datetime.now(UTC)
    total = 0
    with session_scope() as s:
        for ch in s.scalars(select(Channel).where(Channel.enabled.is_(True))).all():
            accs = s.scalars(
                select(Account).where(Account.channel_id == ch.id, Account.status.in_(("warming", "active")))
            ).all()
            if accs:
                total += max(limits.pace(a, ch, now).per_day for a in accs)
    return total


def budget(now: datetime | None = None) -> int:
    """How many unposted clips may be waiting at once (0 = no accounts → no limit is applied)."""
    return math.ceil(capacity(now) * BUDGET_FACTOR)


def _stock_rows(s) -> list[tuple[int, str | None]]:  # noqa: ANN001
    """(clip id, creator slug) of every clip still waiting: in Review, or approved but not out yet."""
    pending = s.execute(
        select(Clip.id, Source.creator_slug)
        .join(Moment, Moment.id == Clip.moment_id)
        .join(Source, Source.id == Moment.source_id)
        .where(Clip.status.in_(("pending_review", "rendering")))
    ).all()
    queued = s.execute(
        select(Clip.id, Source.creator_slug)
        .join(Moment, Moment.id == Clip.moment_id)
        .join(Source, Source.id == Moment.source_id)
        .join(Post, Post.clip_id == Clip.id)
        .where(Clip.status == "approved", Post.status.in_(WAITING_POSTS))
        .distinct()
    ).all()
    return [(cid, slug) for cid, slug in {*pending, *queued}]


def stock() -> int:
    """Clips waiting now (Review + approved but not posted yet)."""
    with session_scope() as s:
        return len(_stock_rows(s))


def room(creator_slug: str | None = None, now: datetime | None = None) -> int | None:
    """
    How many more clips to render now; None = no budget applies (no channels / accounts yet).
    With a creator: at most a fair share of the budget for that creator, so one big VOD can't
    take every slot from the others.
    """
    total = budget(now)
    if total <= 0:
        return None
    with session_scope() as s:
        rows = _stock_rows(s)
    free = max(0, total - len(rows))
    if creator_slug is None:
        return free
    creators = {slug for _cid, slug in rows if slug} | {creator_slug}
    share = math.ceil(total / len(creators))
    mine = sum(1 for _cid, slug in rows if slug == creator_slug)
    return max(0, min(free, share - mine))


def render_count(target: int, *, typed: bool, live: bool, creator_slug: str | None) -> int:
    """
    Of `target` clips wanted for one video, how many to render now.
      typed  the user typed the number → respected as is
      live   live cuts are many and cheap → only what fits (0 is fine, moments are saved)
      else   normal / campaign videos → what fits, but at least the single best one
    """
    if typed:
        return target
    free = room(creator_slug)
    if free is None:
        return target
    if live:
        return min(target, free)
    return max(1, min(target, free))


def expire_stale(now: datetime | None = None) -> int:
    """
    Review clips nobody approved: non-campaign ones after EXPIRE_AFTER, campaign ones once their
    campaign ended / is gone / was left. Expired clips keep their row + moment (render again later)
    and lose their file. Returns how many expired.
    """
    from samclips import paths
    from samclips.services.pipeline import load_options

    now = now or datetime.now(UTC)
    cutoff = (now - EXPIRE_AFTER).replace(tzinfo=None)
    expired = 0
    with session_scope() as s:
        rows = s.execute(
            select(Clip, Moment.source_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .where(Clip.status == "pending_review")
        ).all()
        for clip, source_id in rows:
            campaign_id = load_options(source_id).get("campaign_id")
            if campaign_id:
                camp = s.get(Campaign, int(campaign_id))
                over = camp is None or camp.left_at is not None or camp.status in ("gone", "ended")
                if not over:
                    continue  # campaign clips keep their campaign's life
            elif (clip.created_at or now.replace(tzinfo=None)) > cutoff:
                continue
            clip.status, clip.error = "expired", "not reviewed in time (clip budget)"
            for name in ("clip.mp4", "clip_before.mp4", "thumb.jpg"):
                (paths.clip_dir(clip.id) / name).unlink(missing_ok=True)
            clip.file_path = None
            expired += 1
    if expired:
        log.info("Clip budget: %d stale clip(s) expired", expired)
    return expired
