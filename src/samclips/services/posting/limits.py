"""
posting/limits.py — posting limits that keep accounts alive (PLAN "Scaling safely" B).

Why: the channel was set to 500 posts/account/day, 10 min apart, day and night → Instagram banned
the account and TikTok shadow-banned it. The platforms don't publish their limits, so these are our
own safe numbers, and the settings can no longer go above them.

    pace(acc, channel, now)        → Pace(per_day, gap_min, tier): what the scheduler may use
    brake(account_id, reason)      action-block / "try again later" / dead reach → 48 h pause,
                                   daily limit halved, one Telegram message
    is_block_error(text)           does an upload error look like the platform pushing back?
    check_reach(account_id)        shadow-ban sign: recent posts ~0 views while older ones did fine
    raise_caps(now)                weekly: a braked account that stayed healthy gets +1/day back

Tiers (account age = days since it was added to SamClips):
    warming   status "warming" or < 14 days   2/day, ≥ 4 h apart
    normal    14–30 days                      5/day, ≥ 2 h apart
    proven    30+ days                        8/day, ≥ 90 min apart
A brake halves the account's number (Account.daily_cap); +1 back per healthy week up to the tier.
Hard ceiling over everything: 10/day, ≥ 60 min. The channel's own numbers can only be SLOWER.
"""

import logging
import re
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Account, Channel, Post

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- the numbers

HARD_MAX_PER_DAY = 10  # never more than this per account per day, whatever the settings say
HARD_MIN_GAP_MIN = 60  # never closer than this between two posts on one account

# tier → (posts per day, minimum gap in minutes)
TIERS: dict[str, tuple[int, int]] = {
    "warming": (2, 240),
    "normal": (5, 120),
    "proven": (8, 90),
}
WARMING_DAYS = 14  # an account younger than this is still warming up
PROVEN_DAYS = 30  # …and older than this (with no recent brake) is proven

BRAKE_HOURS = 48  # how long a braked account posts nothing
RAISE_EVERY = timedelta(days=7)  # a halved limit grows back by 1 per healthy week

# Upload errors that mean "the platform is pushing back" (not a broken page / missing file)
_BLOCK_WORDS = re.compile(
    r"action (was )?blocked|try again later|temporarily (blocked|restricted|locked)|we restrict|"
    r"too many (requests|attempts|uploads|posts)|rate.?limit|spam|community guidelines|suspicious activity|"
    r"account (is )?(restricted|suspended|limited)|unusual activity",
    re.IGNORECASE,
)

# Shadow-ban check: the newest posts (each ≥ 24 h old) all near zero, while older ones did fine
REACH_RECENT = 5  # how many of the newest settled posts are looked at
REACH_DEAD_VIEWS = 20  # each of them at or below this many views …
REACH_HEALTHY_MEDIAN = 300  # … while the posts before them had at least this median
REACH_SETTLE = timedelta(hours=24)  # a post younger than this hasn't had its chance yet


@dataclass(frozen=True)
class Pace:
    """What the scheduler may do on one account today."""

    per_day: int
    gap_min: int
    tier: str  # warming | normal | proven
    braked: bool = False  # True = halved after a block (Account.daily_cap is set)


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes → they are UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def tier(acc: Account, now: datetime) -> str:
    """
    warming | normal | proven — from the account's status and age. A brake doesn't change the tier:
    its halved Account.daily_cap does the slowing down and grows back +1 a week towards the tier.
    """
    age = now - (_utc(acc.created_at) or now)
    if acc.status == "warming" or age < timedelta(days=WARMING_DAYS):
        return "warming"
    if age >= timedelta(days=PROVEN_DAYS):
        return "proven"
    return "normal"


def pace(acc: Account, channel: Channel, now: datetime | None = None) -> Pace:
    """
    The account's pace: the SLOWEST of the channel's setting, the account's tier, a brake's halved
    limit and the hard ceiling. A channel set to "500 a day, 10 min apart" still gets the safe numbers.
    """
    now = now or datetime.now(UTC)
    t = tier(acc, now)
    tier_day, tier_gap = TIERS[t]
    per_day = min(channel.posts_per_day or tier_day, tier_day, HARD_MAX_PER_DAY)
    if acc.daily_cap:  # halved by a brake, growing back weekly
        per_day = min(per_day, acc.daily_cap)
    gap = max(channel.min_gap_min or 0, tier_gap, HARD_MIN_GAP_MIN)
    return Pace(per_day=max(1, per_day), gap_min=gap, tier=t, braked=bool(acc.daily_cap))


def not_before(acc: Account) -> datetime | None:
    """The earliest time this account may post again (platform cap or our brake), None = now."""
    times = [t for t in (_utc(acc.blocked_until), _utc(acc.braked_until)) if t is not None]
    return max(times) if times else None


# ---------------------------------------------------------------- auto-brake


def is_block_error(text: str | None) -> bool:
    """Does this upload error look like the platform pushing back (action block, rate limit, spam)?"""
    return bool(text and _BLOCK_WORDS.search(text))


def brake(account_id: int, reason: str, now: datetime | None = None) -> bool:
    """
    Pause the account for BRAKE_HOURS and halve its daily limit, then re-space its posts.
    A second sign during a running brake only stays quiet (no double halving, no second message).
    Returns True when a NEW brake started.
    """
    from samclips.services.posting import scheduler

    now = now or datetime.now(UTC)
    with session_scope() as s:
        acc = s.get(Account, account_id)
        if acc is None:
            return False
        running = _utc(acc.braked_until)
        if running is not None and running > now:
            return False  # already braked: one message per episode
        channel = s.get(Channel, acc.channel_id)
        current = pace(acc, channel, now).per_day
        acc.daily_cap = max(1, current // 2)
        acc.braked_until = now + timedelta(hours=BRAKE_HOURS)
        acc.braked_at = now
        acc.cap_raised_at = None  # the weekly raise counts from this brake
        acc.brake_reason = reason[:300]
        platform, handle, cap, until = acc.platform, acc.handle, acc.daily_cap, acc.braked_until
    log.warning("Account #%d (%s %s) braked: %s", account_id, platform, handle, reason)
    scheduler.reschedule_all(now)  # its posts move behind the brake (the scheduler honours braked_until)
    _tell_brake(platform, handle, reason, cap, until)
    return True


def _tell_brake(platform: str, handle: str, reason: str, cap: int, until: datetime) -> None:
    """One Telegram message per brake."""
    from samclips.core.timefmt import day_clock
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    notify(messages.build(
        "🛑", f"Slowed down · {platform} {handle}",
        facts=[("💬", reason[:250]),
               ("⏸", f"No posts on this account until {day_clock(until)} ({BRAKE_HOURS} h)"),
               ("📉", f"Then max {cap} a day — +1 back each healthy week"),
               ("✅", "Other accounts keep posting")],
        note="This protects the account from a ban. Nothing to do unless it keeps happening.",
    ))  # fmt: skip


def check_reach(account_id: int, now: datetime | None = None) -> bool:
    """
    Shadow-ban sign: the REACH_RECENT newest settled posts all have ≤ REACH_DEAD_VIEWS views while the
    posts before them had a median ≥ REACH_HEALTHY_MEDIAN. Brakes the account and returns True if so.
    """
    now = now or datetime.now(UTC)
    settled_before = (now - REACH_SETTLE).replace(tzinfo=None)  # stored naive (UTC)
    with session_scope() as s:
        acc = s.get(Account, account_id)
        if acc is None:
            return False
        braked_at = _utc(acc.braked_at)
        if braked_at is not None and now - braked_at < RAISE_EVERY:
            return False  # just braked: give it a week before judging again
        views = s.scalars(
            select(Post.views)
            .where(Post.account_id == account_id, Post.status == "posted", Post.views.is_not(None),
                   Post.posted_at <= settled_before)
            .order_by(Post.posted_at.desc())
            .limit(REACH_RECENT + 20)
        ).all()  # fmt: skip
    if not reach_looks_dead(list(views)):
        return False
    return brake(account_id, f"last {REACH_RECENT} posts got almost no views (possible shadow-ban)", now)


def reach_looks_dead(views_newest_first: list[int]) -> bool:
    """Pure check (tested on its own): newest REACH_RECENT all near zero, the older ones healthy."""
    recent, older = views_newest_first[:REACH_RECENT], views_newest_first[REACH_RECENT:]
    if len(recent) < REACH_RECENT or len(older) < 3:
        return False  # not enough history to tell a ban from a slow start
    return all(v <= REACH_DEAD_VIEWS for v in recent) and statistics.median(older) >= REACH_HEALTHY_MEDIAN


def check_all_reach(now: datetime | None = None) -> int:
    """check_reach on every account (after a tracker run). Returns how many got braked."""
    with session_scope() as s:
        ids = s.scalars(select(Account.id).where(Account.status.in_(("warming", "active")))).all()
    return sum(1 for aid in ids if check_reach(aid, now))


def raise_caps(now: datetime | None = None) -> int:
    """
    Weekly: a braked account whose brake is over and that stayed healthy (no new brake for a week)
    gets +1 post a day back; once back at its tier's number the extra limit is dropped.
    Returns how many accounts were raised.
    """
    now = now or datetime.now(UTC)
    raised = 0
    with session_scope() as s:
        for acc in s.scalars(select(Account).where(Account.daily_cap.is_not(None))).all():
            until = _utc(acc.braked_until)
            if until is not None and until > now:
                continue  # still braked
            last = _utc(acc.cap_raised_at) or _utc(acc.braked_at) or now
            if now - last < RAISE_EVERY:
                continue  # not a full healthy week yet
            channel = s.get(Channel, acc.channel_id)
            full = TIERS[tier(acc, now)][0]
            acc.daily_cap += 1
            acc.cap_raised_at = now
            if acc.daily_cap >= min(full, channel.posts_per_day or full):
                acc.daily_cap = None  # fully recovered
            raised += 1
            log.info("Account #%d: daily limit back up to %s", acc.id, acc.daily_cap or "its tier")
    return raised
