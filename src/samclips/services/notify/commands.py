"""
notify/commands.py — the Telegram mini dashboard: type a command to the bot, get an answer.

    /status     is everything running? queue, review, posts, recordings, disk, RAM, paused?
    /review     the next 5 clips waiting for review (previews with Approve / Reject buttons)
    /posts      next scheduled posts + latest posted ones with their views
    /campaigns  your joined campaigns + progress (Make clips / Rules / Leave buttons)
    /discover   best campaigns you haven't joined (Rules / Join buttons, sorting)
    /creators   creators we clip: clips, approval rate, posts, views
    /live       live watchlist: who is live / recording now
    /earnings   estimated + paid earnings per campaign
    /summary    the daily summary right now
    /pause      stop taking jobs, posting, scanning and new recordings
    /resume     start again
    /settings   change settings with buttons (notify/settings_bot.py)
    /alerts     live alerts per creator (on / off buttons): joined campaigns + creators you clipped
    /clip <link> [n]  clip a video (any link the dashboard takes); sending just a link works too
    /help       this list

Replies use the same layout as every other alert (notify/messages.py). Only the configured chat
can use the bot (checked in review_bot.handle_message).

Each command is a small function returning a Reply (text, buttons, picture) so it can be tested
without Telegram. /campaigns, /creators and /live answer with a picture board (notify/boards.py).
"""

import html
import logging
import re
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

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
from samclips.services.notify import boards
from samclips.services.notify.messages import build, esc

log = logging.getLogger(__name__)


class Reply(NamedTuple):
    """A command's answer: Telegram HTML text, optional tap buttons, optional picture (sent as a photo)."""

    text: str
    buttons: list | None = None
    photo: Path | None = None  # a board from notify/boards.py; `text` becomes its caption


# Shown in Telegram's "/" menu (setMyCommands) — (command, short description)
MENU = [
    ("status", "Is everything running?"),
    ("review", "Next clips to review"),
    ("posts", "Scheduled + latest posts"),
    ("accounts", "Accounts: today's limit, reach, brakes"),
    ("campaigns", "Your joined campaigns"),
    ("discover", "Find new campaigns"),
    ("creators", "Creators we clip"),
    ("live", "Live watchlist"),
    ("earnings", "Earnings so far"),
    ("summary", "Today's summary"),
    ("pause", "Pause everything"),
    ("resume", "Resume"),
    ("alerts", "Live alerts per creator"),
    ("clip", "Clip a video link"),
    ("settings", "Change settings"),
    ("help", "All commands"),
]


def _local(dt: datetime | None) -> str:
    """'Sat 14:05' in the laptop's time zone (DB times are naive UTC)."""
    if dt is None:
        return "?"
    from samclips.core.timefmt import day_clock

    return day_clock(dt)  # 12-hour clock, e.g. "Sat 1:05 PM"


def _views(n: int | None) -> str:
    """'12.4K views' / '—'."""
    if n is None:
        return "views not read yet"
    return f"{n / 1000:.1f}K views" if n >= 10_000 else f"{n:,} views"


# ---------------------------------------------------------------- commands


# /help: commands in groups (heading, [(command, icon, what it does)]) + a tap button for each
HELP_GROUPS = [
    ("📊 Check in", [("status", "🩺", "is everything running?"), ("summary", "📊", "today in numbers"),
                    ("earnings", "💰", "money so far")]),
    ("🎬 Clips & posts", [("clip", "✂️", "send a video link → clips"), ("review", "📥", "clips waiting for you"),
                         ("posts", "📤", "scheduled + latest posts"),
                         ("accounts", "👥", "today's limit per account")]),
    ("🎯 Find work", [("campaigns", "🎯", "your joined campaigns"), ("discover", "🧭", "find new campaigns"),
                     ("creators", "👤", "who we clip"),
                     ("live", "🔴", "streamers live / recording"), ("alerts", "🔔", "live alerts on/off")]),
    ("⚙️ Control", [("pause", "⏸", "stop everything new"), ("resume", "▶️", "start again"),
                    ("settings", "⚙️", "change settings")]),
]  # fmt: skip


def cmd_help() -> Reply:
    """The command menu: grouped list + one tap button per command (2 per row)."""
    blocks = ["🎬 <b>SamClips</b> — your clipping assistant"]
    for heading, cmds in HELP_GROUPS:
        lines = "\n".join(f"{icon} /{cmd} — {esc(what)}" for cmd, icon, what in cmds)
        blocks.append(f"<b>{esc(heading)}</b>\n{lines}")
    blocks.append(
        "<i>Tap a button below, or type a command. Clip previews and campaign alerts arrive by themselves.</i>"
    )
    # Buttons: "cmd:<name>" → review_bot.handle_press runs the command and sends its answer
    flat = [(cmd, icon) for _h, cmds in HELP_GROUPS for cmd, icon, _w in cmds]
    buttons = [
        [{"text": f"{icon} {cmd.capitalize()}", "callback_data": f"cmd:{cmd}"} for cmd, icon in flat[i : i + 2]]
        for i in range(0, len(flat), 2)
    ]
    return Reply("\n\n".join(blocks), buttons)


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


_ACCOUNT_ICON = {"active": "🟢", "warming": "🌱", "braked": "🛑", "blocked": "⏸", "logged_out": "🔑", "paused": "⚫"}


def cmd_accounts() -> Reply:
    """Per account: status, today's counter (AI · manual) vs its safe limit, next slot, reach, brake."""
    from datetime import datetime as dt

    from samclips.services.posting import accounts

    rows = accounts.overview()
    if not rows:
        return Reply(build("👥", "Accounts", facts=[("💬", "No accounts yet — add them on the Posting page")]))
    sections = []
    for a in rows:
        t = a["today"]
        lines = [
            f"{_ACCOUNT_ICON.get(a['status'], '•')} {a['status']} · {a['tier']} ({a['per_day']}/day, "
            f"≥ {a['gap_min']} min apart)",
            f"📊 Today {t['used']}/{t['limit']} (AI {t['ai']} · manual {t['manual']})",
            f"⏭ Next free slot: {_local(dt.fromisoformat(a['next_slot'])) if a['next_slot'] else '—'}",
            f"📈 Reach: {a['health']['label']}"
            + (f" (last 5: ~{a['health']['recent']:,} · before: ~{a['health']['before']:,})"
               if a["health"]["recent"] is not None and a["health"]["before"] is not None else ""),
        ]  # fmt: skip
        if a["brake"]:
            lines.append(f"🛑 Braked until {_local(dt.fromisoformat(a['brake']['until']))}: {a['brake']['reason']}")
        sections.append((f"{a['platform'].title()} {a['handle']}", lines))
    return Reply(build("👥", "Accounts", sections=sections))


def _pay_chip(c) -> tuple[str, str] | None:  # noqa: ANN001 - Campaign row
    """('$10K pool', 'purple') / ('$2/1K views', 'green') / None."""
    from samclips.services.notify.cards import _money

    if c.pay_model == "pool" and c.pool_usd:
        return f"{_money(c.pool_usd)} pool", "purple"
    if c.rate_per_1k:
        return f"{_money(c.rate_per_1k)}/1K views", "green"
    if c.pool_usd:
        return f"{_money(c.pool_usd)} pool", "purple"
    return None


_KEYCAP = {1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣"}  # number emojis matching the picture's rank badges


# /campaigns sort buttons: short label per scout.SORTS key (tap → "cs:<key>" → the board again, sorted)
SORT_BUTTONS = [("score", "🏆 Best fit"), ("new", "🆕 Newest"), ("quiet", "👥 Fewest clippers"),
                ("budget", "💰 Biggest"), ("pay", "💵 $ per 1K"), ("crowded", "🔥 Most clippers")]  # fmt: skip


def cmd_discover(sort: str = "score") -> Reply:
    """
    /discover — the top 5 campaigns you have NOT joined (joined ones are on /campaigns, like the
    dashboard) as a picture board; numbered caption; Rules / Join / Open buttons per campaign,
    then sort buttons (best fit, newest, fewest clippers, biggest, $ per 1K, most clippers).
    """
    from samclips.services import avatars
    from samclips.services.notify.cards import _money
    from samclips.services.scout import pictures
    from samclips.services.scout import service as scout
    from samclips.services.scout.sites import BY_KEY

    camps = [c for c in scout.top(n=20, sort=sort) if c.status != "gone" and not c.joined_at][:5]
    if not camps:
        return Reply(build("🧭", "Nothing new to discover", note="Campaign Scout scans every hour."))
    items, lines, buttons = [], [], []
    for rank, c in enumerate(camps, start=1):
        site = BY_KEY[c.site].name if c.site in BY_KEY else c.site
        who = c.creator or c.organizer or site
        # Chips: pay · money left · joined
        chips = [ch for ch in [_pay_chip(c)] if ch]
        if c.budget_usd:
            chips.append((f"{_money(max(0.0, c.budget_usd - (c.spent_usd or 0)))} left", "orange"))
        if c.clippers:
            chips.append((f"{_crowd(c.clippers)} clippers", "grey"))
        if c.joined_at:
            chips.append(("Joined", "green"))
        items.append(
            boards.CampaignItem(
                rank=rank, title=c.title, subtitle=f"{who} · {site}",
                banner=pictures._saved(c.image_url) if c.image_url else None,
                avatar=avatars.file_for(c.creator_slug) if c.creator_slug else None,
                avatar_name=who, chips=chips, score=c.score,
            )
        )  # fmt: skip
        # Caption: ONE short line per campaign (the picture has the full titles) — fits a phone line
        pay = _pay_chip(c)
        pay_text = pay[0].replace(" views", "") if pay else "pay ?"
        crowd = f" · 👥 {_crowd(c.clippers)}" if c.clippers else ""
        lines.append(f"{_KEYCAP[rank]} <b>{esc(_short(who, 16))}</b> · {esc(pay_text)}{crowd} · Fit {c.score:.0f}")
        # One row of buttons per campaign, numbered like the picture
        row = [{"text": f"📋 Rules {rank}", "callback_data": f"cb:{c.id}"}]
        if not c.joined_at:
            row.append({"text": f"✅ Join {rank}", "callback_data": f"cj:{c.id}"})
        if (c.url or "").startswith("http"):
            row.append({"text": f"🌐 Open {rank}", "url": c.url})
        buttons.append(row)
    label = dict(SORT_BUTTONS).get(sort, "🏆 Best fit")
    caption = (
        f"🧭 <b>Discover</b> · {esc(label)}\n\n"
        + "\n".join(lines)
        + "\n\n<i>📋 Rules  ·  ✅ Join  ·  🌐 Open — tap below · last buttons sort the list</i>"
    )
    # Sort buttons (the current one marked ✓), 3 per row
    sort_row = [
        {"text": ("✓ " if key == sort else "") + text, "callback_data": f"cs:{key}"} for key, text in SORT_BUTTONS
    ]
    buttons += [sort_row[i : i + 3] for i in range(0, len(sort_row), 3)]
    buttons.append([{"text": "🎯 Your campaigns", "callback_data": "cmd:campaigns"}])
    try:
        photo = boards.campaigns_board(items)
    except Exception:  # drawing failed → the text still works
        log.warning("Campaigns board failed", exc_info=True)
        photo = None
    return Reply(caption, buttons, photo)


def cmd_campaigns() -> Reply:
    """
    /campaigns — the campaigns you JOINED (like the dashboard's Campaigns page): a picture board of up to
    5, one caption line each with its progress, and per campaign 🎬 Make clips · 📋 Rules · 🚪 Leave.
    New campaigns are on /discover.
    """
    from samclips.services import avatars
    from samclips.services.notify.cards import _money
    from samclips.services.scout import pictures
    from samclips.services.scout import service as scout
    from samclips.services.scout.sites import BY_KEY

    mine = [(c, x) for c, x in scout.joined() if c.status not in ("gone", "ended")]
    discover = [{"text": "🧭 Discover campaigns", "callback_data": "cmd:discover"}]
    if not mine:
        note = "Find one on /discover and tap Join — its rules come right after."
        return Reply(build("🎯", "No campaigns joined yet", note=note), [discover])
    items, lines, buttons = [], [], []
    for rank, (c, x) in enumerate(mine[:5], start=1):
        site = BY_KEY[c.site].name if c.site in BY_KEY else c.site
        who = c.creator or c.organizer or site
        p = x["progress"]
        chips = [ch for ch in [_pay_chip(c)] if ch]
        if c.budget_usd:
            chips.append((f"{_money(max(0.0, c.budget_usd - (c.spent_usd or 0)))} left", "orange"))
        chips.append(("Joined", "green") if x["usable"] else ("Can't post", "orange"))
        items.append(
            boards.CampaignItem(
                rank=rank, title=c.title, subtitle=f"{who} · {site}",
                banner=pictures._saved(c.image_url) if c.image_url else None,
                avatar=avatars.file_for(c.creator_slug) if c.creator_slug else None,
                avatar_name=who, chips=chips, score=c.score,
            )
        )  # fmt: skip
        # Caption line: who · progress (videos → clips → posts → views), or why it can't be used
        if not x["usable"]:
            state = "⚠️ none of our platforms"
        elif not c.brief:
            state = "rules not read yet"
        elif not any(p.values()):
            state = "no clips yet — tap 🎬"
        elif p["videos_working"] and not (p["clips_waiting"] or p["clips_approved"] or p["posts_live"]):
            state = f"⏳ {p['videos_working']} video(s) in the queue — clips come after"
        else:
            state = (f"🎬 {p['videos']} · ✂️ {p['clips_waiting']} to review · 📤 {p['posts_live']} posted"
                     + (f" · 👁 {_views(p['views'])}" if p["views"] else ""))  # fmt: skip
        tags = f" · {' '.join(x['required_tags'][:2])}" if x["required_tags"] else ""
        lines.append(f"{_KEYCAP[rank]} <b>{esc(_short(who, 16))}</b>{esc(tags)}\n      {esc(state)}")
        row = []
        if x["usable"] and c.brief:
            row.append({"text": f"🎬 Clips {rank}", "callback_data": f"cc:{c.id}"})
        row.append({"text": f"📋 Rules {rank}", "callback_data": f"cb:{c.id}"})
        row.append({"text": f"🚪 Leave {rank}", "callback_data": f"cx:{c.id}"})
        buttons.append(row)
    more = f"\n\n<i>+{len(mine) - 5} more on the dashboard</i>" if len(mine) > 5 else ""
    caption = (
        f"🎯 <b>Your campaigns</b> · {len(mine)} joined\n\n" + "\n".join(lines) + more
        + "\n\n<i>🎬 Make clips · 📋 Rules · 🚪 Leave (asks first) — tap below</i>"
    )
    buttons.append(discover)
    try:
        photo = boards.campaigns_board(items, "Your campaigns", f"{len(mine)} joined")
    except Exception:  # drawing failed → the text still works
        log.warning("Campaigns board failed", exc_info=True)
        photo = None
    return Reply(caption, buttons, photo)


def _short(text: str, n: int) -> str:
    """Cut `text` to n characters with …"""
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _crowd(n: int) -> str:
    """832 → '832', 1300 → '1.3K'."""
    return f"{n / 1000:.1f}K".replace(".0K", "K") if n >= 1000 else str(n)


def cmd_creators() -> Reply:
    """
    Creators as a picture grid (photo, name, clips + approval, views + campaigns, best campaign pay):
    the ones we clip first (most clips), then creators with open campaigns (best campaign first).
    """
    from samclips.core.models import Campaign
    from samclips.services import avatars

    with session_scope() as s:
        creators = s.scalars(select(Creator)).all()
        # Open, non-gambling campaigns per creator (best score first)
        camps: dict[str, list] = {}
        for c in s.scalars(
            select(Campaign)
            .where(Campaign.status != "gone", Campaign.gambling.is_(False), Campaign.creator_slug.is_not(None),
                   Campaign.left_at.is_(None))
            .order_by(Campaign.score.desc())
        ).all():
            camps.setdefault(c.creator_slug, []).append(c)
        rows = []  # (sort key, CreatorItem, caption line)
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
            mine = camps.get(cr.slug, [])
            if not clips and not mine:
                continue  # nothing to show for this creator
            reviewed = statuses.get("approved", 0) + statuses.get("rejected", 0)
            rate = f" · {statuses.get('approved', 0) / reviewed:.0%} approved" if reviewed else ""
            line1 = f"{clips} clips{rate}" if clips else "No clips yet"
            seen = _views(int(views or 0)) if clips else "no views yet"
            line2 = f"{seen} · {len(mine)} campaign{'s' if len(mine) != 1 else ''}"
            item = boards.CreatorItem(
                name=cr.name, avatar=avatars.file_for(cr.slug), line1=line1, line2=line2,
                chip=_pay_chip(mine[0]) if mine else None,
            )  # fmt: skip
            # Clipped creators first (most clips), then by their best campaign's score
            key = (0, -clips, cr.name) if clips else (1, -(mine[0].score if mine else 0), cr.name)
            rows.append((key, item, f"{cr.name} — {line1}"))
    if not rows:
        return Reply(build("👤", "No creators yet", note="They appear when you clip someone or a campaign names them."))
    rows.sort(key=lambda r: r[0])
    shown = rows[:9]
    caption = "👤 <b>Creators</b>\n\n" + "\n".join(f"• {esc(line)}" for _k, _i, line in shown)
    if len(rows) > len(shown):
        caption += f"\n\n<i>+{len(rows) - len(shown)} more on the dashboard's Creators page</i>"
    try:
        photo = boards.creators_board([item for _k, item, _l in shown])
    except Exception:
        log.warning("Creators board failed", exc_info=True)
        photo = None
    return Reply(caption, None, photo)


_LIVE_ICON = {"recording": "🔴", "live": "🟢", "off": "⚫", "error": "⚠️"}  # caption line per channel status


def _channel_name(c) -> str:  # noqa: ANN001 - LiveChannel row
    """Readable name of a watchlist channel ('@IShowSpeed', 'kaicenat', a channel id → its creator)."""
    if c.handle.startswith("channel/"):
        return c.creator or "YouTube channel"
    return c.handle


def cmd_live() -> Reply:
    """Watchlist as a picture board: streamer photo, platform, Recording / Live / Offline / Off."""
    from samclips.services import avatars, creators

    alive = control.alive("live")
    with session_scope() as s:
        chans = s.scalars(select(LiveChannel).order_by(LiveChannel.enabled.desc(), LiveChannel.handle)).all()
        rec = {
            ch_id: (m, sp, cl, st)
            for ch_id, m, sp, cl, st in s.execute(
                select(
                    LiveSession.channel_id,
                    LiveSession.chat_messages,
                    LiveSession.spikes,
                    LiveSession.clips_queued,
                    LiveSession.started_at,
                ).where(LiveSession.status == "recording")  # fmt: skip
            ).all()
        }
        items, lines = [], []
        for c in chans[:8]:
            name = _channel_name(c)
            # Photo: the creator's saved picture (by creator name, else by handle)
            # (aliases match "kaicenat" → kai-cenat; unknown names fall back to their slug → initials)
            slug = creators.match(c.creator or name.lstrip("@")) or creators.slugify(c.creator or name.lstrip("@"))
            # Sessions marked "recording" while the watcher is down are crash leftovers → not recording
            if not c.enabled:
                status, detail = "off", "switched off — turn on in the dashboard's Live page"
            elif alive and c.id in rec:
                m, sp, cl, st = rec[c.id]
                status, detail = "recording", f"since {_local(st)} · {m:,} chat msgs · {sp} spikes · {cl} clips"
            elif alive and c.status == "live":
                status, detail = "live", "live now"
            else:
                status, detail = ("error", c.last_error or "") if c.status == "error" else ("idle", "")
            items.append(boards.LiveItem(name=name, platform=c.platform, avatar=avatars.file_for(slug),
                                         status=status, detail=detail[:90]))  # fmt: skip
            lines.append(f"{_LIVE_ICON.get(status, '⚪')} {esc(name)} · {c.platform}")
    running = "running" if alive else "NOT running — start <code>samclips live run</code>"
    caption = f"🔴 <b>Live</b> · watcher {running}\n\n" + ("\n".join(lines) or "Watchlist is empty.")
    if len(chans) > 8:
        caption += f"\n<i>+{len(chans) - 8} more on the dashboard's Live page</i>"
    try:
        photo = boards.live_board(items, alive) if items else None
    except Exception:
        log.warning("Live board failed", exc_info=True)
        photo = None
    return Reply(caption, None, photo)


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


def cmd_settings() -> Reply:
    """The settings menu (notify/settings_bot.py) — its buttons change settings in place."""
    from samclips.services.notify import settings_bot

    text, rows = settings_bot.home()
    return Reply(text, rows)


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


# ---------------------------------------------------------------- /alerts


def alerts_screen() -> tuple[str, list]:
    """
    /alerts: who you get "is live → Record?" alerts for, one tap button per creator (🔔 on / 🔕 off).
    Also used to redraw the same message after a tap ("wt:<slug>:<1|0>").
    """
    from samclips.services.live import campaign_watch

    every = get_settings().campaign_watch_sec
    rows = campaign_watch.candidates()[:20]
    head = "🔔 <b>Live alerts</b>"
    if every <= 0:
        head += " · <b>all off</b> (tap ⏱ below to turn on)"
    else:
        head += f" · checked every {every // 60} min" if every >= 60 else f" · checked every {every}s"
    if not rows:
        body = (
            "Nobody yet. Creators appear here when you <b>join a campaign</b> or <b>clip one of their "
            "videos</b>: then you get a Telegram with 🔴 Record when they go live."
        )
    else:
        body = "\n".join(
            f"{'🔔' if r['on'] else '🔕'} <b>{esc(r['name'])}</b> · <i>{esc(_short_reason(r['reason']))}</i>"
            for r in rows
        )
        body += "\n\n<i>Tap a name to switch it. 🔴 Record clips that stream only; the next one asks again.</i>"
    # Two creators per row; the button shows the CURRENT state, a tap flips it
    buttons = [
        [
            {
                "text": f"{'🔔' if r['on'] else '🔕'} {r['name']}"[:40],
                "callback_data": f"wt:{r['slug']}:{0 if r['on'] else 1}"[:64],
            }
            for r in rows[i : i + 2]
        ]
        for i in range(0, len(rows), 2)
    ]
    buttons.append([{"text": "⏱ How often / all off", "callback_data": "st:i:campaign_watch_sec"}])
    return f"{head}\n\n{body}", buttons


def _short_reason(reason: str) -> str:
    """'You clipped them before' → 'clipped before'; a campaign title → 'campaign: <title>'."""
    from samclips.services.live.campaign_watch import CLIPPED_BEFORE

    return "clipped before" if reason == CLIPPED_BEFORE else f"campaign: {reason[:40]}"


def cmd_alerts() -> Reply:
    """Live alerts per creator, with on/off buttons."""
    text, buttons = alerts_screen()
    return Reply(text, buttons)


# ---------------------------------------------------------------- /clip <link>

_URL = re.compile(r"(https?://\S+)", re.I)


def clip_link(text: str) -> Reply:
    """
    "/clip https://youtu.be/abc 5" or just a pasted link → queued like the dashboard's Make clips.
    The creator is found after the download (the uploader's channel); clips arrive here for review.
    """
    from samclips.services.pipeline import queue_source

    m = _URL.search(text or "")
    if not m:
        return Reply(
            build(
                "✂️",
                "Send me a video link",
                facts=[("🔗", "e.g. /clip https://youtu.be/abc 5")],
                note="Any link the dashboard takes: YouTube, Twitch / Kick VODs, Drive, a video file. "
                "The number (how many clips) is optional.",
            )
        )
    url = m.group(1).rstrip(").,>")
    after = text[m.end() :].split()
    # Optional clip count right after the link (1–50)
    count = int(after[0]) if after and after[0].isdigit() and 0 < int(after[0]) <= 50 else None
    # origin = telegram: its posts are counted per account like every other clip (posting/accounts.py)
    source_id, _job_id = queue_source(url, count, {"origin": "telegram"})
    worker = "" if control.alive("worker") else " ⚠️ The worker isn't running: start <code>samclips worker</code>."
    return Reply(
        build(
            "✂️",
            f"Clipping video #{source_id}",
            headline=url[:120],
            facts=[
                ("🎯", f"{count} clips" if count else "How many: automatic (by length)"),
                ("👤", "Creator: found from the channel after download"),
            ],
            note=f"Previews arrive here for review when they're ready.{worker}",
        )
    )


def cmd_clip() -> Reply:
    """Bare /clip (no link) → how to use it."""
    return clip_link("")


COMMANDS: dict[str, Callable[[], Reply]] = {
    "start": cmd_help,
    "help": cmd_help,
    "status": cmd_status,
    "review": cmd_review,
    "posts": cmd_posts,
    "accounts": cmd_accounts,
    "campaigns": cmd_campaigns,
    "discover": cmd_discover,
    "creators": cmd_creators,
    "live": cmd_live,
    "earnings": cmd_earnings,
    "summary": cmd_summary,
    "pause": cmd_pause,
    "resume": cmd_resume,
    "settings": cmd_settings,
    "alerts": cmd_alerts,
    "clip": cmd_clip,
}


def parse(text: str) -> str | None:
    """'/status@SamClipsBot extra' → 'status' (None when it isn't a command)."""
    text = (text or "").strip()
    if not text.startswith("/"):
        return None
    parts = text[1:].split()
    return (parts[0].split("@")[0].lower() or None) if parts else None


def answer(text: str) -> Reply:
    """The reply to one message (unknown commands get the help list; a link → clip it)."""
    name = parse(text)
    # "/clip <link>" or a message containing a video link → clip it
    if name == "clip" or (name is None and _URL.search(text or "")):
        try:
            return clip_link(text)
        except Exception as exc:
            log.exception("Clip from Telegram failed")
            return Reply(build("⚠️", "Couldn't queue that link", facts=[("💬", str(exc)[:200])]))
    func_ = COMMANDS.get(name or "")
    if func_ is None:
        help_ = cmd_help()
        return help_._replace(text="I don't know that one.\n\n" + help_.text) if name else help_
    try:
        # Simple commands return (text, buttons) tuples → normalise to a Reply
        return Reply(*func_())
    except Exception as exc:  # a broken command must not kill the bot loop
        log.exception("Telegram command /%s failed", name)
        return Reply(build("⚠️", f"/{name} failed", facts=[("💬", str(exc)[:200])]))
