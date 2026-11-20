"""
notify/commands.py — the Telegram mini dashboard: type a command to the bot, get an answer.

    /status     is everything running? queue, review, posts, recordings, disk, RAM, paused?
    /review     the next 5 clips waiting for review (previews with Approve / Reject buttons)
    /posts      next scheduled posts + latest posted ones with their views
    /campaigns  best open campaigns (Rules / Join buttons)
    /creators   creators we clip: clips, approval rate, posts, views
    /live       live watchlist: who is live / recording now
    /earnings   estimated + paid earnings per campaign
    /summary    the daily summary right now
    /pause      stop taking jobs, posting, scanning and new recordings
    /resume     start again
    /help       this list

Replies use the same layout as every other alert (notify/messages.py). Only the configured chat
can use the bot (checked in review_bot.handle_message).

Each command is a small function returning (text, buttons) so it can be tested without Telegram.
"""

import html
import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import func, select

from samclips import paths
from samclips.config import get_settings
from samclips.core import control
from samclips.core.db import session_scope
from samclips.core.models import (
    Account,
    Clip,
    Creator,
    Job,
    LiveChannel,
    LiveSession,
    Moment,
    Post,
    Source,
)
from samclips.services.notify.messages import build, esc

log = logging.getLogger(__name__)

Reply = tuple[str, list | None]  # (Telegram HTML text, inline keyboard rows or None)

# Shown in Telegram's "/" menu (setMyCommands) — (command, short description)
MENU = [
    ("status", "Is everything running?"),
    ("review", "Next clips to review"),
    ("posts", "Scheduled + latest posts"),
    ("campaigns", "Best open campaigns"),
    ("creators", "Creators we clip"),
    ("live", "Live watchlist"),
    ("earnings", "Earnings so far"),
    ("summary", "Today's summary"),
    ("pause", "Pause everything"),
    ("resume", "Resume"),
    ("help", "All commands"),
]


def _local(dt: datetime | None) -> str:
    """'Sat 14:05' in the laptop's time zone (DB times are naive UTC)."""
    if dt is None:
        return "?"
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone().strftime("%a %H:%M")


def _views(n: int | None) -> str:
    """'12.4K views' / '—'."""
    if n is None:
        return "views not read yet"
    return f"{n / 1000:.1f}K views" if n >= 10_000 else f"{n:,} views"


# ---------------------------------------------------------------- commands


def cmd_help() -> Reply:
    """List of commands."""
    # Built by hand: build()'s sections show at most 8 lines, the menu has more
    lines = "\n".join(f"/{c} — {esc(d)}" for c, d in MENU)
    return f"🤖 <b>SamClips commands</b>\n\n{lines}", None


def cmd_status() -> Reply:
    """Health + queue at a glance."""
    from samclips.core.resources import free_ram_gb

    settings = get_settings()
    with session_scope() as s:
        queued = s.scalar(select(func.count(Job.id)).where(Job.status == "queued")) or 0
        running = s.scalars(select(Job.type).where(Job.status == "running")).all()
        waiting = s.scalar(select(func.count(Clip.id)).where(Clip.status == "pending_review")) or 0
        scheduled = s.scalar(select(func.count(Post.id)).where(Post.status == "scheduled")) or 0
        recording = s.scalar(select(func.count(LiveSession.id)).where(LiveSession.status == "recording")) or 0
    paused = control.paused_info()
    disk_gb = shutil.disk_usage(paths.data_dir()).free / 1e9
    worker = "✅ running" if control.alive("worker") else "❌ not running"
    live = "✅ running" if control.alive("live") else "— not running"
    facts = [
        ("⏸", f"PAUSED (by {paused.get('by')}) — /resume to start again" if paused else None),
        ("⚙️", f"Worker {worker}" + (f" · now: {', '.join(running)}" if running else "")),
        ("🔴", f"Live watcher {live}" + (f" · {recording} recording" if control.alive("live") else "")),
        ("📋", f"{queued} job(s) waiting"),
        ("📥", f"{waiting} clip(s) waiting for review"),
        ("📤", f"{scheduled} post(s) scheduled" + (" · 🧪 dry run" if settings.posting_dry_run else "")),
        ("💾", f"{disk_gb:.0f} GB free disk · {free_ram_gb():.1f} GB free RAM"),
    ]
    return build("🩺", "Status", facts=facts), None


def cmd_review() -> Reply:
    """Send previews of the next clips waiting for review (in the background)."""
    import threading

    from samclips.services.notify import review_bot

    with session_scope() as s:
        total = s.scalar(select(func.count(Clip.id)).where(Clip.status == "pending_review")) or 0
        ids = s.scalars(
            select(Clip.id).where(Clip.status == "pending_review").order_by(Clip.created_at.desc()).limit(5)
        ).all()
    if not ids:
        return build("📥", "Nothing to review", note="New clips arrive here as soon as they're made."), None

    def _send() -> None:
        # One preview after the other (uploads are slow on mobile data)
        for cid in ids:
            try:
                review_bot.send_preview(cid)
            except Exception:
                log.warning("Preview of clip #%d failed", cid, exc_info=True)

    threading.Thread(target=_send, daemon=True, name="tg-review").start()
    return build("📥", f"Sending {len(ids)} of {total} clip(s) to review", note="Previews follow in a moment."), None


def cmd_posts() -> Reply:
    """Upcoming + latest posts."""
    with session_scope() as s:
        upcoming = s.execute(
            select(Post.id, Post.clip_id, Post.platform, Post.scheduled_at, Account.handle)
            .join(Account, Account.id == Post.account_id)
            .where(Post.status == "scheduled")
            .order_by(Post.scheduled_at)
            .limit(5)
        ).all()
        latest = s.execute(
            select(Post.id, Post.platform, Post.views, Post.post_url, Moment.hook)
            .join(Clip, Clip.id == Post.clip_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .where(Post.status == "posted")
            .order_by(Post.posted_at.desc())
            .limit(5)
        ).all()
    up = [f"{_local(at)} · {pf} {h} · clip #{cid}" for _pid, cid, pf, at, h in upcoming]
    text = build(
        "📤",
        "Posts",
        sections=[("⏰ Next", up or ["nothing scheduled"])],
    )
    # Latest posts with tappable links (built by hand: links can't go through build()'s escaping)
    if latest:
        rows = []
        for _pid, pf, views, url, hook in latest:
            label = esc(f"“{(hook or 'clip')[:45]}” · {pf} · {_views(views)}")
            href = html.escape(url or "", quote=True)  # inside an attribute → quotes escaped too
            rows.append(f'•  <a href="{href}">{label}</a>' if url else f"•  {label}")
        text += "\n\n<b>✅ Latest</b>\n" + "\n".join(rows)
    return text, None


def cmd_campaigns() -> Reply:
    """Top open campaigns with Rules / Join buttons."""
    from samclips.services.scout import service as scout

    camps = [c for c in scout.top(n=12) if c.status != "gone"][:5]
    if not camps:
        return build("🎯", "No campaigns yet", note="Campaign Scout scans every hour."), None
    lines, buttons = [], []
    for c in camps:
        pay = f"${c.rate_per_1k:g}/1K" if c.rate_per_1k else (f"${c.pool_usd:,.0f} pool" if c.pool_usd else "pay ?")
        joined = " · ✅ joined" if c.joined_at else ""
        lines.append(f"#{c.id} {c.title[:60]} — {pay} · score {c.score:.0f}{joined}")
        row = [{"text": f"📋 #{c.id} rules", "callback_data": f"cb:{c.id}"}]
        if not c.joined_at:
            row.append({"text": f"➕ Join #{c.id}", "callback_data": f"cj:{c.id}"})
        buttons.append(row)
    return build("🎯", "Best open campaigns", sections=[("Top 5", lines)]), buttons


def cmd_creators() -> Reply:
    """Creators with their clip / post numbers."""
    with session_scope() as s:
        creators = s.scalars(select(Creator).order_by(Creator.name)).all()
        lines = []
        for cr in creators:
            # Clips of this creator, by status
            statuses = dict(
                s.execute(
                    select(Clip.status, func.count(Clip.id))
                    .join(Moment, Moment.id == Clip.moment_id)
                    .join(Source, Source.id == Moment.source_id)
                    .where(Source.creator_slug == cr.slug)
                    .group_by(Clip.status)
                ).all()
            )
            views = s.scalar(
                select(func.coalesce(func.sum(Post.views), 0))
                .join(Clip, Clip.id == Post.clip_id)
                .join(Moment, Moment.id == Clip.moment_id)
                .join(Source, Source.id == Moment.source_id)
                .where(Source.creator_slug == cr.slug, Post.status == "posted")
            )
            clips = sum(statuses.values())
            if not clips:
                continue
            reviewed = statuses.get("approved", 0) + statuses.get("rejected", 0)
            rate = f" · {statuses.get('approved', 0) / reviewed:.0%} approved" if reviewed else ""
            lines.append(f"{cr.name} — {clips} clips{rate} · {_views(int(views or 0))}")
    if not lines:
        return build("👤", "No creators with clips yet"), None
    return build("👤", "Creators", sections=[("Clips · approval · views", lines[:15])]), None


def cmd_live() -> Reply:
    """Watchlist + what's recording."""
    with session_scope() as s:
        chans = s.scalars(select(LiveChannel).order_by(LiveChannel.handle)).all()
        rec = s.execute(
            select(
                LiveChannel.handle,
                LiveSession.chat_messages,
                LiveSession.spikes,
                LiveSession.clips_queued,
                LiveSession.started_at,
            )  # fmt: skip
            .join(LiveChannel, LiveChannel.id == LiveSession.channel_id)
            .where(LiveSession.status == "recording")
        ).all()
        icon = {"recording": "🔴", "live": "🟢", "error": "⚠️"}
        watch = [f"{icon.get(c.status, '⚪')} {c.platform}:{c.handle}" + ("" if c.enabled else " (off)") for c in chans]
    alive = control.alive("live")
    # Sessions still marked "recording" while the watcher is down are leftovers of a crash
    # (closed on its next start) → don't show them as recording
    now_rec = (
        [f"{h} · since {_local(st)} · {m} chat msgs · {sp} spikes · {cl} clips" for h, m, sp, cl, st in rec]
        if alive
        else []
    )
    running = "running" if alive else "NOT running — start `samclips live run`"
    return (
        build(
            "🔴",
            "Live",
            facts=[("⚙️", f"Live watcher {running}")],
            sections=[("Recording now", now_rec), ("Watchlist", watch or ["empty"])],
        ),
        None,
    )


def cmd_earnings() -> Reply:
    """Estimated + paid earnings."""
    from samclips.services.tracker import earnings

    sm = earnings.summary()
    lines = [
        f"{c.title[:50]} — {c.posts} posts · {_views(c.views)} · "
        + ("pool (paid at the end)" if c.pay_model == "pool" else f"≈ ${c.estimated_usd:,.2f}")
        for c in sm.campaigns[:8]
    ]
    facts = [
        ("💰", f"≈ ${sm.estimated_usd:,.2f} estimated (views × rate − site fee)"),
        ("🏦", f"${sm.paid_usd:,.2f} actually paid out"),
        ("🏊", f"{sm.pool_views:,} views on pool campaigns" if sm.pool_views else None),
    ]
    return (
        build(
            "💰",
            "Earnings",
            facts=facts,
            sections=[("Per campaign", lines)],
            note="Add a payout on the Stats page or with `samclips earnings add`.",
        ),  # fmt: skip
        None,
    )


def cmd_summary() -> Reply:
    """The daily summary, now."""
    from samclips.services.tracker import summary

    return summary.build_text(summary.day_numbers(), title="Summary so far"), None


def cmd_pause() -> Reply:
    """Pause the automation."""
    control.pause("telegram")
    return (
        build(
            "⏸",
            "Paused",
            facts=[("⚙️", "No new jobs, posts, scans or recordings")],
            note="Running recordings finish normally. /resume to start again.",
        ),  # fmt: skip
        None,
    )


def cmd_resume() -> Reply:
    """Resume after /pause."""
    was = control.is_paused()
    control.resume()
    return build("▶️", "Resumed" if was else "Wasn't paused", facts=[("⚙️", "Everything runs again")]), None


COMMANDS: dict[str, Callable[[], Reply]] = {
    "start": cmd_help,
    "help": cmd_help,
    "status": cmd_status,
    "review": cmd_review,
    "posts": cmd_posts,
    "campaigns": cmd_campaigns,
    "creators": cmd_creators,
    "live": cmd_live,
    "earnings": cmd_earnings,
    "summary": cmd_summary,
    "pause": cmd_pause,
    "resume": cmd_resume,
}


def parse(text: str) -> str | None:
    """'/status@SamClipsBot extra' → 'status' (None when it isn't a command)."""
    text = (text or "").strip()
    if not text.startswith("/"):
        return None
    parts = text[1:].split()
    return (parts[0].split("@")[0].lower() or None) if parts else None


def answer(text: str) -> Reply:
    """The reply to one message (unknown commands get the help list)."""
    name = parse(text)
    func_ = COMMANDS.get(name or "")
    if func_ is None:
        reply, kb = cmd_help()
        return ("I don't know that one.\n\n" + reply if name else reply), kb
    try:
        return func_()
    except Exception as exc:  # a broken command must not kill the bot loop
        log.exception("Telegram command /%s failed", name)
        return build("⚠️", f"/{name} failed", facts=[("💬", str(exc)[:200])]), None
