"""
posting/scheduler.py — approved clip → scheduled posts on a channel's accounts (PLAN Phase 6c).

    schedule_clip(clip_id, channel_id)   one Post per account (platforms the campaign allows),
                                         each at its account's next free slot, after the
                                         duplicate guard (Uniqueness Ledger, PLAN 4.4)
    on_approved(clip_id)                 called when a clip is approved: 1 channel → schedule now;
                                         several → the caller asks which (Telegram buttons)

Slots per account: inside the channel's posting hours, at most the account's safe daily number and
at least its safe gap apart (posting/limits.py: tier by account age, brakes, hard ceiling 10/day ·
60 min — the channel's posts_per_day / min_gap_min can only make it slower), plus a random
0–JITTER_MIN min on top so the times don't look machine-made.

    reschedule_all()                     re-space every scheduled post with the current pace
                                         (after the channel's gap / daily limit / hours change)
"""

import logging
import random
import re
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post, Source
from samclips.services.posting import accounts as accounts_mod
from samclips.services.posting import audiences, limits

log = logging.getLogger(__name__)

ACTIVE_STATUSES = ("scheduled", "posting", "posted")  # posts that count for limits + duplicates
JITTER_MIN = 5  # random extra minutes on top of the gap: gap 10 → posts 10–15 min apart


class Blocked(Exception):
    """The duplicate guard refused this post (the reason is the message)."""


def cancel_clip_posts(clip_id: int) -> int:
    """Cancel the clip's posts that haven't gone out yet. Returns how many were cancelled."""
    with session_scope() as s:
        posts = s.scalars(select(Post).where(Post.clip_id == clip_id, Post.status == "scheduled")).all()
        for p in posts:
            p.status = "cancelled"
        return len(posts)


def on_approved(clip_id: int) -> list[Post] | None:
    """
    Clip approved → schedule it on the channel that fits (pick_channel); None = several fit equally
    and nothing decides between them → the caller asks which one (Telegram buttons).
    """
    with session_scope() as s:
        ids = list(s.scalars(select(Channel.id).where(Channel.enabled.is_(True))).all())
    if not ids:
        return []  # no channels yet → nothing to schedule (approve still works as before)
    if len(ids) == 1:
        return schedule_clip(clip_id, ids[0])
    chosen = pick_channel(clip_id)
    return schedule_clip(clip_id, chosen) if chosen else None


def pick_channel(clip_id: int, now: datetime | None = None) -> int | None:
    """
    Which channel a clip goes to when there are several (PLAN scaling C — more accounts, each its
    own identity; ONE channel per clip, never the same clip spread over several):
        1. the campaign's pinned channels (Campaign.channel_slugs), if it has any
        2. else channels whose niche matches the video's niche / creator / the campaign's tags
        3. among those: the one with the most free room today (its accounts' safe limits − used)
    None = no channel fits the niche at all → ask the user.
    """
    from samclips.services.pipeline import load_options

    now = now or datetime.now(UTC)
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        moment = s.get(Moment, clip.moment_id) if clip else None
        if moment is None:
            return None
        opts = load_options(moment.source_id)
        src_creator = s.scalar(select(Source.creator_slug).where(Source.id == moment.source_id))
        camp = s.get(Campaign, int(opts["campaign_id"])) if opts.get("campaign_id") else None
        channels = s.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        pinned = set(camp.channel_slugs or []) if camp else set()
        if pinned:
            fitting = [c for c in channels if c.slug in pinned]
        else:
            words = {w.lower() for w in [opts.get("niche"), opts.get("creator"), src_creator,
                                         *((camp.tags or []) if camp else [])] if w}  # fmt: skip
            fitting = [c for c in channels if c.niche and c.niche.lower() in words]
        if not fitting:
            return None
        rooms = []
        for ch in fitting:
            accs = s.scalars(
                select(Account).where(Account.channel_id == ch.id, Account.status.in_(("warming", "active")))
            ).all()
            room = 0
            for acc in accs:
                t = accounts_mod.today(acc, ch, s, now)
                room += max(0, t.limit - t.used)
            rooms.append((room, -ch.id, ch.id))  # most room first; the older channel on a tie
        best = max(rooms)
        return best[2]


def schedule_clip(
    clip_id: int, channel_id: int, now: datetime | None = None, platforms: set[str] | None = None
) -> list[Post]:
    """
    Create one scheduled Post per suitable account of the channel. Blocked ones get status 'blocked'.
    `platforms` (Studio's Post panel) = only these of the channel's accounts; the campaign's own
    platform list still applies on top.
    """
    from samclips.services.pipeline import load_options

    now = now or datetime.now(UTC)
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            raise ValueError(f"Clip {clip_id} not found")
        moment = s.get(Moment, clip.moment_id)
        channel = s.get(Channel, channel_id)
        accounts = s.scalars(
            select(Account).where(Account.channel_id == channel_id, Account.status.in_(("warming", "active")))
        ).all()  # (variable name kept; the accounts MODULE is imported as accounts_mod)
        options = load_options(moment.source_id)
        campaign_id = options.get("campaign_id")
        origin = accounts_mod.origin_of(options)  # ai | live | telegram | studio — same queue for all
        allowed = _allowed_platforms(s, campaign_id)
        deadline = _campaign_deadline(s, campaign_id)
        caption = _post_text(moment)
        created: list[Post] = []
        notices: list[tuple[str, str]] = []  # (cooldown key, message) — sent after the commit
        for acc in accounts:
            if allowed and acc.platform not in allowed:
                continue
            if platforms and acc.platform not in platforms:
                continue  # not picked in Studio's Post panel
            post = Post(clip_id=clip_id, account_id=acc.id, platform=acc.platform, campaign_id=campaign_id,
                        caption=caption, scheduled_at=now, origin=origin)  # fmt: skip
            try:
                _guard(s, clip, moment, acc.platform, campaign_id)
                # Today's counter BEFORE this post: full → the slot lands on a later day → tell the user
                t = accounts_mod.today(acc, channel, s, now)
                post.scheduled_at = _next_slot(s, acc, channel, now, campaign_id)
                windows = audiences.windows_for(channel.audience, channel.window_start, channel.window_end)
                if t.used >= t.limit and audiences.day_key(post.scheduled_at, windows) != t.day:
                    text = accounts_mod.full_today_notice(acc.platform, acc.handle, t, post.scheduled_at, deadline)
                    notices.append((f"full:{acc.id}:{t.day}", text))
            except Blocked as exc:
                post.status, post.error = "blocked", str(exc)
            s.add(post)
            created.append(post)
        s.flush()
        s.expunge_all()
    for p in created:
        log.info("Clip #%d → %s %s (%s)", clip_id, p.platform, p.status, p.error or p.scheduled_at.isoformat())
    _send_notices(notices)
    return created


def _send_notices(notices: list[tuple[str, str]]) -> None:
    """'Full today' messages — once per account per day (a batch of approvals sends one, not ten)."""
    if not notices:
        return
    from samclips.services.notify.telegram import notify

    for key, text in notices:
        try:
            notify(text, key=key, cooldown_sec=20 * 3600)
        except Exception:  # never fail scheduling over a message
            log.debug("full-today notice failed", exc_info=True)


def _campaign_deadline(s, campaign_id: int | None) -> datetime | None:  # noqa: ANN001
    """The campaign's end date from its rules ("2026-12-15" / ISO), None if unknown or unreadable."""
    if not campaign_id:
        return None
    c = s.get(Campaign, int(campaign_id))
    text = str(((c.brief or {}).get("deadline") if c else None) or "").strip()
    if not text:
        return None
    try:
        d = datetime.fromisoformat(text[:19])
    except ValueError:
        return None  # free text ("until the budget runs out") → no check
    if len(text) <= 10:  # date only → the end of that day
        d = d.replace(hour=23, minute=59)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def cancel(post_id: int) -> None:
    """Cancel a scheduled post."""
    with session_scope() as s:
        post = s.get(Post, post_id)
        if post and post.status == "scheduled":
            post.status = "cancelled"


# ---------------------------------------------------------------- duplicate guard (Uniqueness Ledger)


def _guard(s, clip: Clip, moment: Moment, platform: str, campaign_id: int | None) -> None:  # noqa: ANN001
    """Raise Blocked if this post would duplicate something (see PLAN 4.4)."""
    if clip.status != "approved":
        raise Blocked("clip isn't approved")
    # Budget guard (A4): a campaign that's spent / ended / locked can't pay for more posts
    if campaign_id:
        from samclips.services.automation import exhausted

        why = exhausted(s.get(Campaign, int(campaign_id)))
        if why:
            raise Blocked(f"campaign can't take more clips: {why}")
    # 1. This clip already on this platform (any of our accounts)
    if s.scalar(select(Post.id).where(Post.clip_id == clip.id, Post.platform == platform,
                                      Post.status.in_(ACTIVE_STATUSES))):  # fmt: skip
        raise Blocked(f"this clip is already on {platform}")
    # 2. The same moment (overlapping part of the same video) already on this platform
    others = s.execute(
        select(Moment.start_sec, Moment.end_sec)
        .join(Clip, Clip.moment_id == Moment.id)
        .join(Post, Post.clip_id == Clip.id)
        .where(
            Moment.source_id == moment.source_id,
            Post.platform == platform,
            Post.status.in_(ACTIVE_STATUSES),
            Clip.id != clip.id,
        )  # fmt: skip
    ).all()
    for a, b in others:
        overlap = max(0.0, min(b, moment.end_sec) - max(a, moment.start_sec))
        if overlap > 0.5 * (moment.end_sec - moment.start_sec):
            raise Blocked(f"the same moment is already on {platform}")
    # 3. One clip = one campaign (campaigns reject content reused from another campaign)
    other_campaign = s.scalar(
        select(Post.campaign_id).where(
            Post.clip_id == clip.id,
            Post.status.in_(ACTIVE_STATUSES),
            Post.campaign_id.is_not(None),
            Post.campaign_id != campaign_id,
        )  # fmt: skip
    )
    if other_campaign:
        raise Blocked(f"this clip is already used for campaign #{other_campaign}")


# ---------------------------------------------------------------- slots


def _next_slot(s, acc: Account, channel: Channel, now: datetime, campaign_id: int | None = None) -> datetime:  # noqa: ANN001
    """
    The account's next free posting time (UTC): inside the channel's audience windows (each in its
    own time zone, see posting/audiences.py), under the daily limit, at least `min_gap_min` from any
    other post on this account, plus a random 0–JITTER_MIN min on top (never closer than the gap to
    the NEXT post either). A campaign clip also stays under the campaign's own "max N posts a day"
    rule (per account), when its rules state one.
    """
    windows = audiences.windows_for(channel.audience, channel.window_start, channel.window_end)
    # Safe pace (posting/limits.py): the slowest of the channel setting, the account's tier, a brake
    # and the hard ceiling — the channel's numbers can make posting slower, never faster
    p = limits.pace(acc, channel, now)
    per_day = p.per_day
    gap = timedelta(minutes=p.gap_min)
    taken = [
        t.replace(tzinfo=UTC) if t.tzinfo is None else t
        for t in s.scalars(
            select(Post.scheduled_at).where(Post.account_id == acc.id, Post.status.in_(ACTIVE_STATUSES))
        ).all()
    ]
    per_day_count = Counter(audiences.day_key(t, windows) for t in taken)
    # The campaign's own daily limit: this account's posts for the same campaign, per day
    camp_limit = _campaign_daily_limit(s, campaign_id)
    camp_count = Counter(
        audiences.day_key(t.replace(tzinfo=UTC) if t.tzinfo is None else t, windows)
        for t in s.scalars(
            select(Post.scheduled_at).where(
                Post.account_id == acc.id, Post.campaign_id == campaign_id, Post.status.in_(ACTIVE_STATUSES)
            )
        ).all()
    ) if camp_limit else Counter()
    candidate = now + timedelta(minutes=5)
    # The platform refuses uploads until then (YouTube daily limit), or our own brake after a block
    until = limits.not_before(acc)
    if until is not None:
        candidate = max(candidate, until)
    for _ in range(20_000):  # each pass jumps past a post / to the next window → ends fast
        slot = audiences.next_in_window(candidate, windows)
        if slot is None:
            break
        day = audiences.day_key(slot, windows)
        if per_day_count[day] >= per_day or (camp_limit and camp_count[day] >= camp_limit):
            candidate = slot + timedelta(minutes=30)  # day full → move on towards the next day
            continue
        clash = [t for t in taken if abs(t - slot) < gap]
        if clash:
            candidate = max(clash) + gap  # jump straight past the post that's in the way
            continue
        # Human-looking time: a random 0–JITTER_MIN min later — if that's still in the window and
        # still a full gap away from every other post (also the next one)
        jittered = slot + timedelta(seconds=random.randint(0, JITTER_MIN * 60))
        ok = audiences.in_window(jittered, windows) and not any(abs(t - jittered) < gap for t in taken)
        return (jittered if ok else slot).astimezone(UTC)
    raise Blocked("no free slot in the next 14 days")


def reschedule_all(now: datetime | None = None) -> int:
    """
    Re-space every scheduled post with the channel's current pace (gap, daily limit, hours), keeping
    their order — except that posts of campaigns that are full right now go last (they can't earn).
    Used after the pace changes / a pause / downtime. Returns how many posts got a new time.
    """
    now = now or datetime.now(UTC)
    moved = 0
    with session_scope() as s:
        posts = s.scalars(select(Post).where(Post.status == "scheduled").order_by(Post.scheduled_at)).all()
        # Posts that can EARN go first: a campaign that's full right now (Content Rewards' clip limit)
        # can't take submissions, so its posts move behind the ones whose campaign still can
        full = set(s.scalars(select(Campaign.id).where(Campaign.submit_limit_at.is_not(None))).all())
        posts.sort(key=lambda p: (p.campaign_id in full, p.scheduled_at))
        for p in posts:  # out of the way first, so each one is re-placed among the ones already done
            p.status = "rescheduling"
        s.flush()
        for p in posts:
            acc = s.get(Account, p.account_id)
            channel = s.get(Channel, acc.channel_id)
            p.status = "scheduled"
            try:
                p.scheduled_at = _next_slot(s, acc, channel, now, p.campaign_id)
            except Blocked as exc:
                p.status, p.error = "blocked", str(exc)
            s.flush()
            moved += 1
    log.info("Rescheduled %d post(s) with the current pace", moved)
    return moved


# ---------------------------------------------------------------- helpers


def _campaign_daily_limit(s, campaign_id: int | None) -> int | None:  # noqa: ANN001
    """The campaign rules' "max N posts a day" (None = no campaign / no limit stated)."""
    if not campaign_id:
        return None
    c = s.get(Campaign, int(campaign_id))
    limit = (c.brief or {}).get("posts_per_day_limit") if c else None
    return int(limit) if limit and limit >= 1 else None


def _allowed_platforms(s, campaign_id: int | None) -> set[str]:  # noqa: ANN001
    """
    Platforms the campaign allows, in our names (empty set = no restriction / no campaign).
    The site's own platform list (Campaign.platforms, e.g. Content Rewards' data) wins over the
    rules text: a campaign can link a generic rules doc ("TikTok, Reels, Shorts or X") while the
    campaign itself only takes X posts. Both known → only the platforms in both.
    A campaign none of our platforms fits → {"none"}, so no account matches.
    """
    if not campaign_id:
        return set()
    c = s.get(Campaign, int(campaign_id))
    if c is None:
        return set()
    from_rules = platform_names(" ".join((c.brief or {}).get("platforms") or []))
    from_site = platform_names(" ".join(c.platforms or []))
    if from_site and from_rules:
        return (from_site & from_rules) or from_site  # rules text disagreeing → trust the site
    return from_site or from_rules


def platform_names(text: str) -> set[str]:
    """Platform words ("YouTube Shorts, Instagram Reels, TikTok, X") → our names."""
    names = text.lower()
    out = set()
    if "tiktok" in names:
        out.add("tiktok")
    if "youtube" in names or "shorts" in names:
        out.add("youtube")
    if "instagram" in names or "reels" in names:
        out.add("instagram")
    if re.search(r"\bx\b|twitter", names):
        out.add("x")
    if "facebook" in names:
        out.add("facebook")
    return out


OUR_PLATFORMS = {"youtube", "instagram", "tiktok"}  # what SamClips can post to


def usable_campaign(campaign_id: int) -> bool:
    """Can we post this campaign's clips anywhere? (False for e.g. an X-only campaign)"""
    with session_scope() as s:
        allowed = _allowed_platforms(s, campaign_id)
    return not allowed or bool(allowed & OUR_PLATFORMS)


def _post_text(m: Moment) -> str:
    """Caption + hashtags as posted (no caption → the hook, so a post is never empty)."""
    tags = " ".join(f"#{h.lstrip('#')}" for h in (m.hashtags or []))
    return f"{m.caption or m.hook}\n\n{tags}".strip()
