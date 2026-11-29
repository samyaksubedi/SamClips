"""
services/automation.py — the "More automation" items that run by themselves (PLAN A2, A4, A6).

    A4  guard_budgets()      a joined campaign whose budget is ≥ 90 % used, or that ended / was locked /
                             disappeared → no new clips for it, its not-yet-posted posts cancelled, one
                             Telegram warning + the next best similar open campaign
        exhausted(c)         the test the scheduler uses too (no posts for a spent campaign)
    A6  repost_winners()     a post that did very well (≥ 50K views, or top 10 % of the last 30 days)
                             → the same clip on its channel's platforms it isn't on yet (never twice on
                             one platform — the scheduler's Uniqueness guard still applies)
    A2  check_uploads()      watched creators (joined campaigns + clipped before, the live-alert list)
                             uploaded a new long video → Telegram "📺 … uploaded …" [🎬 Clip it] [Skip]
        press(data)          the buttons

All of them run from the background lane (hourly / every `upload_alerts_min`).
"""

import json
import logging
import statistics
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips import paths
from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.models import Account, Campaign, Clip, Post

log = logging.getLogger(__name__)

BUDGET_USED_STOP = 0.9  # stop at 90 % spent (the last 10 % goes to clips already submitted)
WINNER_VIEWS = 50_000
WINNER_TOP_SHARE = 0.10
WINNER_MIN_POSTS = 10  # "top 10 %" needs at least this many posts to mean anything
UPLOAD_MIN_SEC = 600  # only long videos (≥ 10 min) are worth clipping; Shorts / clips are ignored


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite gives naive datetimes back → UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _state(name: str) -> dict:
    """A small JSON state file in the data folder."""
    try:
        return json.loads((paths.data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(name: str, data: dict) -> None:
    """Write a state file."""
    (paths.data_dir() / name).write_text(json.dumps(data), encoding="utf-8")


# ---------------------------------------------------------------- A4 budget guard


def exhausted(c: Campaign | None) -> str | None:
    """Why a campaign can't take more clips (None = it still can)."""
    if c is None:
        return None
    if c.left_at is not None:
        return "you left it"
    if c.status in ("gone", "ended", "locked"):
        return {"gone": "it's no longer listed", "ended": "it ended", "locked": "it's locked"}[c.status]
    if c.budget_usd and (c.spent_usd or 0) >= BUDGET_USED_STOP * c.budget_usd:
        return f"{(c.spent_usd or 0) / c.budget_usd:.0%} of its budget is used"
    return None


def guard_budgets() -> int:
    """Stop joined campaigns that can't pay any more. Returns how many were stopped this run."""
    stopped = []
    with session_scope() as s:
        for c in s.scalars(select(Campaign).where(Campaign.joined_at.is_not(None))).all():
            why = exhausted(c)
            if not why or c.budget_stop_at is not None:
                continue
            c.budget_stop_at = datetime.now(UTC)
            posts = s.scalars(select(Post).where(Post.campaign_id == c.id, Post.status == "scheduled")).all()
            for p in posts:
                p.status, p.error = "cancelled", f"campaign stopped: {why}"
            stopped.append((c.id, c.title, why, len(posts), c.creator_slug, list(c.tags or [])))
    for cid, title, why, cancelled, slug, tags in stopped:
        _tell_stopped(cid, title, why, cancelled, _similar(cid, slug, tags))
    return len(stopped)


def _similar(cid: int, slug: str | None, tags: list[str]) -> Campaign | None:
    """The best open campaign of the same creator (or sharing a tag) — a place for the next clips."""
    with session_scope() as s:
        rows = s.scalars(
            select(Campaign).where(Campaign.id != cid, Campaign.status == "open", Campaign.left_at.is_(None),
                                   Campaign.gambling.is_(False)).order_by(Campaign.score.desc())
        ).all()  # fmt: skip
        for c in rows:
            if exhausted(c):
                continue
            if (slug and c.creator_slug == slug) or set(tags) & set(c.tags or []):
                s.expunge(c)
                return c
    return None


def _tell_stopped(cid: int, title: str, why: str, cancelled: int, alt: Campaign | None) -> None:
    """One Telegram warning per stopped campaign."""
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    notify(messages.build(
        "🛑", f"Campaign stopped · {title}",
        facts=[("💬", f"Why: {why}"),
               ("🗑", f"{cancelled} scheduled post(s) cancelled" if cancelled else None),
               ("➡️", f"Similar open campaign: {alt.title} (fit {alt.score:.0f})" if alt else None)],
        note="No new clips are made or posted for it.",
    ))  # fmt: skip
    log.info("Campaign #%d stopped: %s (%d posts cancelled)", cid, why, cancelled)


# ---------------------------------------------------------------- A6 repost winners


def winners(now: datetime | None = None) -> list[int]:
    """Clip ids whose post did very well and that aren't reposted yet."""
    now = now or datetime.now(UTC)
    since = (now - timedelta(days=30)).replace(tzinfo=None)
    settled = (now - timedelta(hours=24)).replace(tzinfo=None)
    with session_scope() as s:
        rows = s.execute(
            select(Post.clip_id, Post.views).join(Clip, Clip.id == Post.clip_id)
            .where(Post.status == "posted", Post.views.is_not(None), Post.posted_at >= since,
                   Post.posted_at <= settled, Clip.reposted_at.is_(None), Clip.status == "approved")
        ).all()  # fmt: skip
    if not rows:
        return []
    views = sorted(v for _c, v in rows)
    top_line = views[int(len(views) * (1 - WINNER_TOP_SHARE))] if len(views) >= WINNER_MIN_POSTS else None
    out = []
    for clip_id, v in rows:
        if v >= WINNER_VIEWS or (top_line is not None and v >= top_line and v > statistics.median(views)):
            out.append(clip_id)
    return sorted(set(out))


def repost_winners(now: datetime | None = None) -> int:
    """Schedule each winner on the platforms of its channel it isn't on yet. Returns new posts."""
    from samclips.services.posting import scheduler

    created = 0
    for clip_id in winners(now):
        with session_scope() as s:
            first = s.scalars(select(Post).where(Post.clip_id == clip_id, Post.status == "posted")).first()
            channel_id = s.get(Account, first.account_id).channel_id if first else None
            live = ("scheduled", "posting", "posted")
            on = set(s.scalars(select(Post.platform).where(Post.clip_id == clip_id, Post.status.in_(live))).all())
            accs = s.scalars(select(Account).where(Account.channel_id == channel_id)).all()
            missing = {a.platform for a in accs} - on
            s.get(Clip, clip_id).reposted_at = datetime.now(UTC)  # tried once, whatever happens
        if not channel_id or not missing:
            continue
        posts = scheduler.schedule_clip(clip_id, channel_id, now, platforms=missing)
        new = [p for p in posts if p.status == "scheduled"]
        created += len(new)
        if new:
            log.info("Winner clip #%d reposted on %s", clip_id, ", ".join(p.platform for p in new))
    return created


# ---------------------------------------------------------------- A2 new upload alerts

UPLOADS_STATE = "upload_alerts.json"  # {"seen": {channel: [ids]}, "pending": {key: {...}}, "last": ts}


def _watched_channels() -> list[tuple[str, str, str]]:
    """(creator slug, name, channel url) for creators whose alerts are on (YouTube / Twitch only)."""
    from samclips.core.models import Creator
    from samclips.services.live import campaign_watch

    on = {c["slug"]: c for c in campaign_watch.candidates() if c.get("on")}
    out = []
    with session_scope() as s:
        for c in s.scalars(select(Creator).where(Creator.slug.in_(list(on)))).all():
            for url in c.stream_channels or []:
                if "youtube.com/" in url or "twitch.tv/" in url:
                    out.append((c.slug, c.name, url))
    return out


def _latest(url: str) -> list[dict]:
    """Newest few long videos of a channel: [{id, title, url, duration}] (yt-dlp, flat = one request)."""
    from yt_dlp import YoutubeDL

    from samclips.services.indexer.collect import base_opts

    page = url.rstrip("/") + ("/videos" if "youtube.com/" in url else "/videos?filter=archives&sort=time")
    opts = {**base_opts(), "extract_flat": "in_playlist", "playlistend": 4, "skip_download": True}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(page, download=False) or {}
    out = []
    for e in info.get("entries") or []:
        vid = e.get("id")
        if not vid:
            continue
        # The flat entry's own link, else its page, else (YouTube) the watch link built from the id
        link = e.get("url") if str(e.get("url", "")).startswith("http") else None
        watch = f"https://www.youtube.com/watch?v={vid}" if "youtube.com/" in url else None
        link = link or e.get("webpage_url") or watch
        out.append({"id": vid, "title": e.get("title") or "video", "duration": e.get("duration"), "url": link})
    return out


def check_uploads(now: datetime | None = None) -> int:
    """Alert on new long uploads of watched creators. The first look at a channel only remembers."""
    every = get_settings().upload_alerts_min
    state = _state(UPLOADS_STATE)
    now = now or datetime.now(UTC)
    if every <= 0 or now.timestamp() - float(state.get("last", 0)) < every * 60:
        return 0
    state["last"] = now.timestamp()
    seen: dict[str, list[str]] = state.setdefault("seen", {})
    pending: dict[str, dict] = state.setdefault("pending", {})
    sent = 0
    for slug, name, url in _watched_channels():
        try:
            videos = _latest(url)
        except Exception as exc:  # one channel failing (or YouTube's bot wall) never stops the rest
            log.warning("Upload check failed for %s: %s", url, exc)
            continue
        first_look = url not in seen
        known = set(seen.get(url, []))
        for v in videos:
            if v["id"] in known:
                continue
            known.add(v["id"])
            if first_look or (v.get("duration") and v["duration"] < UPLOAD_MIN_SEC) or not v.get("url"):
                continue
            key = uuid.uuid4().hex[:8]
            pending[key] = {"url": v["url"], "slug": slug, "title": v["title"]}
            _tell_upload(key, name, v)
            sent += 1
        seen[url] = list(known)[-50:]
    # Old button data older than ~2 days isn't needed any more (keep the file small)
    if len(pending) > 200:
        state["pending"] = dict(list(pending.items())[-200:])
    _save_state(UPLOADS_STATE, state)
    return sent


def _tell_upload(key: str, name: str, v: dict) -> None:
    """Telegram: '📺 <name> uploaded …' with Clip it / Skip."""
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    length = f"{v['duration'] / 3600:.1f} h" if (v.get("duration") or 0) >= 3600 else (
        f"{(v.get('duration') or 0) / 60:.0f} min" if v.get("duration") else "")  # fmt: skip
    notify(messages.build("📺", f"{name} uploaded", headline=v["title"][:150],
                          facts=[("⏱", length or None)], link=("Open video", v["url"])),
           buttons=[[{"text": "🎬 Clip it", "callback_data": f"ul:{key}"},
                     {"text": "Skip", "callback_data": f"ux:{key}"}]])  # fmt: skip


def press(action: str, key: str) -> str:
    """'ul' → queue the video for clipping (its creator set); 'ux' → forget it. Returns the toast."""
    from samclips.services.pipeline import queue_source

    state = _state(UPLOADS_STATE)
    item = (state.get("pending") or {}).pop(key, None)
    _save_state(UPLOADS_STATE, state)
    if item is None:
        return "Already handled"
    if action == "ux":
        return "Skipped"
    source_id, _job = queue_source(item["url"], None, {"creator": item["slug"], "origin": "telegram"})
    return f"Clipping video #{source_id}"
