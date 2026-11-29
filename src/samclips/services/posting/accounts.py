"""
posting/accounts.py — one queue, one counter per account (PLAN "Scaling safely" J).

Every post (automatic, Studio, Telegram link, live) goes through the ONE scheduler and carries its
origin. This module reads that shared queue back per account, so the dashboard, Telegram /accounts
and the scheduler's "day is full" message all show the same numbers.

    origin_of(options)          source options → "ai" | "live" | "telegram" | "studio"
    today(acc, channel, s)      Today(used, limit, ai, manual, day) — posted + scheduled today
    overview(now)               every account: status, pace, today's counter, next free slot,
                                last post, reach health, brake, posts per day for the next days
    full_today_notice(...)      "TikTok @x is full today (3/3) — scheduled for tomorrow 10:30"
"""

import logging
import statistics
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Account, Channel, Post
from samclips.services.posting import audiences, limits

log = logging.getLogger(__name__)

MANUAL_ORIGINS = ("studio",)  # made by hand; everything else counts as AI
COUNTED = ("scheduled", "posting", "posted")  # posts that use up a slot (same as the scheduler)


def origin_of(options: dict) -> str:
    """Where a clip came from, from its source's options (set by Studio / Telegram / the live watcher)."""
    if options.get("origin"):
        return str(options["origin"])
    if options.get("live"):
        return "live"
    return "ai"


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite gives naive datetimes back → UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class Today:
    """One account's counter for its current posting day."""

    used: int  # posted + scheduled today
    limit: int  # safe number for today (posting/limits.py)
    ai: int
    manual: int
    day: str  # the posting day (date in the audience's main time zone)


def _windows(channel: Channel) -> list:
    """The channel's posting windows (shared helper for the day key)."""
    return audiences.windows_for(channel.audience, channel.window_start, channel.window_end)


def today(acc: Account, channel: Channel, s, now: datetime | None = None) -> Today:  # noqa: ANN001
    """Posted + scheduled on the account's current posting day, split AI / manual."""
    now = now or datetime.now(UTC)
    windows = _windows(channel)
    day = audiences.day_key(now, windows)
    rows = s.execute(
        select(Post.scheduled_at, Post.posted_at, Post.origin)
        .where(Post.account_id == acc.id, Post.status.in_(COUNTED))
    ).all()  # fmt: skip
    ai = manual = 0
    for scheduled_at, posted_at, origin in rows:
        when = _utc(posted_at) or _utc(scheduled_at)
        if when is None or audiences.day_key(when, windows) != day:
            continue
        if origin in MANUAL_ORIGINS:
            manual += 1
        else:
            ai += 1
    return Today(used=ai + manual, limit=limits.pace(acc, channel, now).per_day, ai=ai, manual=manual, day=day)


def _status(acc: Account, now: datetime) -> str:
    """warming | active | braked | blocked | logged_out | paused — braked/blocked win while they last."""
    braked = _utc(acc.braked_until)
    if braked is not None and braked > now:
        return "braked"
    blocked = _utc(acc.blocked_until)
    if blocked is not None and blocked > now:
        return "blocked"
    return acc.status


def _health(views_newest_first: list[int]) -> dict:
    """Reach of the last 5 settled posts vs the ones before (shadow-ban early warning)."""
    recent, older = views_newest_first[:5], views_newest_first[5:25]
    if not recent:
        return {"label": "no data yet", "recent": None, "before": None}
    r = int(statistics.median(recent))
    b = int(statistics.median(older)) if older else None
    if limits.reach_looks_dead(views_newest_first):
        label = "reach collapsed"
    elif b and r < b / 4:
        label = "reach dropping"
    else:
        label = "healthy"
    return {"label": label, "recent": r, "before": b}


def overview(now: datetime | None = None, days: int = 4) -> list[dict]:
    """Everything the Accounts page / Telegram /accounts shows, one dict per account."""
    from samclips.services.posting import scheduler

    now = now or datetime.now(UTC)
    settled = (now - limits.REACH_SETTLE).replace(tzinfo=None)
    out: list[dict] = []
    with session_scope() as s:
        for acc in s.scalars(select(Account).order_by(Account.channel_id, Account.id)).all():
            channel = s.get(Channel, acc.channel_id)
            p = limits.pace(acc, channel, now)
            t = today(acc, channel, s, now)
            # Next free slot — the same search the scheduler does (nothing is created)
            try:
                nxt = scheduler._next_slot(s, acc, channel, now) if acc.status in ("warming", "active") else None
            except scheduler.Blocked:
                nxt = None
            last = s.scalars(
                select(Post).where(Post.account_id == acc.id, Post.status == "posted").order_by(Post.posted_at.desc())
            ).first()
            views = s.scalars(
                select(Post.views)
                .where(Post.account_id == acc.id, Post.status == "posted", Post.views.is_not(None),
                       Post.posted_at <= settled)
                .order_by(Post.posted_at.desc())
                .limit(25)
            ).all()  # fmt: skip
            # Scheduled posts per posting day, for the next `days` days (the queue at a glance)
            windows = _windows(channel)
            ahead = Counter(
                audiences.day_key(_utc(at), windows)
                for at in s.scalars(
                    select(Post.scheduled_at).where(Post.account_id == acc.id, Post.status == "scheduled")
                ).all()
            )
            upcoming = []
            for i in range(days):
                key = audiences.day_key(now + timedelta(days=i), windows)
                upcoming.append({"day": key, "scheduled": ahead.get(key, 0)})
            out.append({
                "id": acc.id,
                "channel": channel.name,
                "channel_slug": channel.slug,
                "platform": acc.platform,
                "handle": acc.handle,
                "status": _status(acc, now),
                "tier": p.tier,
                "per_day": p.per_day,
                "gap_min": p.gap_min,
                "today": asdict(t),
                "next_slot": nxt.isoformat() if nxt else None,
                "last_post": {"at": _utc(last.posted_at).isoformat(), "url": last.post_url} if last else None,
                "health": _health(list(views)),
                "brake": {
                    "until": _utc(acc.braked_until).isoformat(),
                    "reason": acc.brake_reason,
                } if acc.braked_until and _utc(acc.braked_until) > now else None,
                "halved_to": acc.daily_cap,
                "blocked_until": _utc(acc.blocked_until).isoformat()
                if acc.blocked_until and _utc(acc.blocked_until) > now else None,
                "upcoming": upcoming,
            })  # fmt: skip
    return out


def full_today_notice(platform: str, handle: str, t: Today, slot: datetime, deadline: datetime | None) -> str:
    """The message when an account's day is full and a post had to move to a later day."""
    from samclips.core.timefmt import day_clock
    from samclips.services.notify import messages

    late = deadline is not None and slot > deadline
    return messages.build(
        "📅", f"{platform.title()} {handle} is full today ({t.used}/{t.limit})",
        facts=[("➡️", f"Scheduled for {day_clock(slot)}"),
               ("🤖", f"Today: {t.ai} AI · {t.manual} manual"),
               ("⚠️", f"That's after the campaign deadline ({day_clock(deadline)}) — pick another account or skip it"
                if late else None)],
        note="The safe daily limit protects the account; it can't be overridden.",
    )  # fmt: skip
