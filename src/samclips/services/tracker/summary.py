"""
tracker/summary.py — the daily Telegram summary (PLAN 6h) + the numbers behind it.

    send_if_due()     worker, every minute: at `daily_summary_hour` (local time) once a day
    day_numbers()     the last 24 hours in numbers (also used by Telegram /status)
    build_text(n)     the message (standard layout from notify/messages.py)

Example:
    📊 Daily summary · Sat 21 Nov

    🎬  9 clips made · 6 approved · 2 rejected
    📥  4 waiting for review
    📤  5 posted · 3 scheduled next
    👀  +12,400 views today · 48,900 total
    🏆  “Speed meets Ronaldo” · 8,200 views (youtube)
    💰  ≈ $31 earned so far (estimate) · $0 paid
    🎯  3 new campaigns · best: Kai Cenat GTA (score 82)
    🤖  41 Claude calls · 0 failed jobs
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from samclips import paths
from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.models import Campaign, ClaudeCall, Clip, Job, Moment, Post

log = logging.getLogger(__name__)


@dataclass
class DayNumbers:
    """Everything the summary shows (last 24 h unless the name says total)."""

    clips_made: int
    approved: int
    rejected: int
    top_reject_reason: str | None
    waiting_review: int
    posted: int
    scheduled_next: int
    post_failures: int
    views_gained: int
    views_total: int
    top_post: tuple[str, int, str] | None  # (hook, views, platform) of today's best post
    estimated_usd: float
    paid_usd: float
    new_campaigns: int
    best_campaign: tuple[str, float] | None  # (title, score)
    claude_calls: int
    failed_jobs: int


def day_numbers(now: datetime | None = None) -> DayNumbers:
    """Collect the last 24 hours' numbers."""
    from samclips.services.tracker import earnings, service

    now = now or datetime.now(UTC)
    since = (now - timedelta(hours=24)).replace(tzinfo=None)  # the DB stores naive UTC
    with session_scope() as s:
        # --- Clips: made today; approved/rejected today (status changed today = updated_at) ---
        made = s.scalar(select(func.count(Clip.id)).where(Clip.created_at >= since)) or 0
        approved = s.scalar(select(func.count(Clip.id)).where(Clip.status == "approved", Clip.updated_at >= since))
        rejected_reasons = s.scalars(
            select(Clip.reject_reason).where(Clip.status == "rejected", Clip.updated_at >= since)
        ).all()
        waiting = s.scalar(select(func.count(Clip.id)).where(Clip.status == "pending_review")) or 0
        # --- Posts ---
        posted = s.scalar(select(func.count(Post.id)).where(Post.status == "posted", Post.posted_at >= since)) or 0
        scheduled = s.scalar(select(func.count(Post.id)).where(Post.status == "scheduled")) or 0
        failed_posts = (
            s.scalar(select(func.count(Post.id)).where(Post.status == "failed", Post.created_at >= since)) or 0
        )
        views_total = s.scalar(select(func.coalesce(func.sum(Post.views), 0)).where(Post.status == "posted")) or 0
        top = s.execute(
            select(Moment.hook, Post.views, Post.platform)
            .join(Clip, Clip.id == Post.clip_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .where(Post.status == "posted", Post.posted_at >= since - timedelta(days=6), Post.views.is_not(None))
            .order_by(Post.views.desc())
            .limit(1)
        ).first()
        # --- Campaigns found today (gambling never counts) ---
        new_camps = s.scalars(
            select(Campaign).where(
                Campaign.first_seen >= since, Campaign.gambling.is_(False), Campaign.left_at.is_(None)
            )
        ).all()
        best = max(new_camps, key=lambda c: c.score, default=None)
        best_campaign = (best.title, best.score) if best else None
        # --- Machine ---
        claude = s.scalar(select(func.count(ClaudeCall.id)).where(ClaudeCall.created_at >= since)) or 0
        failed_jobs = s.scalar(select(func.count(Job.id)).where(Job.status == "failed", Job.updated_at >= since)) or 0
    reasons = [r for r in rejected_reasons if r]
    top_reason = max(set(reasons), key=reasons.count) if reasons else None
    money = earnings.summary()
    return DayNumbers(
        clips_made=made,
        approved=approved or 0,
        rejected=len(rejected_reasons),
        top_reject_reason=top_reason,
        waiting_review=waiting,
        posted=posted,
        scheduled_next=scheduled,
        post_failures=failed_posts,
        views_gained=service.views_gained(now - timedelta(hours=24), now),
        views_total=int(views_total),
        top_post=(top[0] or "", int(top[1]), top[2]) if top else None,
        estimated_usd=money.estimated_usd,
        paid_usd=money.paid_usd,
        new_campaigns=len(new_camps),
        best_campaign=best_campaign,
        claude_calls=claude,
        failed_jobs=failed_jobs,
    )


def build_text(n: DayNumbers, title: str = "Daily summary") -> str:
    """The Telegram message for these numbers."""
    from samclips.services.notify import messages

    clips = f"{n.clips_made} clips made · {n.approved} approved · {n.rejected} rejected"
    if n.top_reject_reason:
        clips += f" (mostly: {n.top_reject_reason})"
    posts = f"{n.posted} posted · {n.scheduled_next} scheduled next"
    if n.post_failures:
        posts += f" · {n.post_failures} failed"
    top = f"“{n.top_post[0][:60]}” · {n.top_post[1]:,} views ({n.top_post[2]})" if n.top_post else None
    camps = f"{n.new_campaigns} new campaign{'s' if n.new_campaigns != 1 else ''}"
    if n.best_campaign:
        camps += f" · best: {n.best_campaign[0][:50]} (score {n.best_campaign[1]:.0f})"
    return messages.build(
        "📊",
        f"{title} · {datetime.now().strftime('%a %d %b')}",
        facts=[
            ("🎬", clips),
            ("📥", f"{n.waiting_review} waiting for review" if n.waiting_review else None),
            ("📤", posts),
            ("👀", f"+{n.views_gained:,} views today · {n.views_total:,} total"),
            ("🏆", top),
            ("💰", f"≈ ${n.estimated_usd:,.2f} earned so far (estimate) · ${n.paid_usd:,.2f} paid"),
            ("🎯", camps),
            ("🤖", f"{n.claude_calls} Claude calls · {n.failed_jobs} failed jobs"),
        ],
        note="Stats page on the laptop: 127.0.0.1:8000/stats",
    )


# ---------------------------------------------------------------- once a day


def _state_file():  # noqa: ANN202 - Path
    return paths.data_dir() / "daily_summary.json"


def is_due(now_local: datetime, hour: int, last_sent: str | None) -> bool:
    """Send when the local hour has been reached and nothing was sent today yet."""
    if hour < 0:
        return False  # switched off
    return now_local.hour >= hour and last_sent != now_local.date().isoformat()


def send_if_due() -> bool:
    """Send the summary once a day at `daily_summary_hour` (local time)."""
    from samclips.services.notify.telegram import notify

    hour = get_settings().daily_summary_hour
    now_local = datetime.now()
    try:
        last = json.loads(_state_file().read_text(encoding="utf-8")).get("last_sent")
    except (OSError, ValueError):
        last = None
    if not is_due(now_local, hour, last):
        return False
    text = build_text(day_numbers())
    if not notify(text):
        return False
    _state_file().write_text(json.dumps({"last_sent": now_local.date().isoformat()}), encoding="utf-8")
    log.info("Daily summary sent")
    return True
