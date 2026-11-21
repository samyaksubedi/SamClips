"""
live/campaign_watch.py — "a creator I care about just went live" → Telegram [🔴 Record] [Skip].

    candidates()       creators of JOINED, still-running campaigns + creators you clipped before,
                       each with an on/off switch (Creator.live_alerts; on by default) — never random ones
    watched()          the ones switched on
    channels_for(slug) their stream channels on Twitch / Kick / YouTube (found once, saved on the creator)
    check_once()       is any of them live? → one alert per stream (not one every check)
    record(...)        the Record button: the channel goes on the watchlist for THIS stream only
                       (`once`), and the live recorder is started if it isn't running
    skip(...)          the Skip button: no more alerts for this stream
    start_thread()     the worker runs check_once() every `campaign_watch_sec` in a background thread
                       (a long render never delays the live check)

Where a creator's channels come from (all of them are checked):
    1. watchlist channels already linked to the creator
    2. links in their campaigns' rules (twitch.tv/…, kick.com/…, youtube.com/@…)
    3. channels we know (creators.KNOWN_CHANNELS)
    4. a guess from the name: twitch.tv/kaicenat, kick.com/kaicenat, youtube.com/@kaicenat — a guessed
       YouTube channel is kept only if its name matches the creator (avoids someone else's channel)

Alert state lives in <data>/campaign_watch.json: {channel url: {"slug", "title", "skipped"}}. When the
channel is offline again its entry is removed, so the NEXT stream gets a new alert.
"""

import json
import logging
import re
import subprocess
import sys
import threading

from sqlalchemy import select

from samclips import paths
from samclips.config import ENV_FILE, get_settings
from samclips.core.db import session_scope
from samclips.core.models import Campaign, Creator, LiveChannel, Source
from samclips.services.live.platforms import Channel, parse_channel

log = logging.getLogger(__name__)

PLATFORM_NAMES = {"twitch": "Twitch", "kick": "Kick", "youtube": "YouTube"}
# Stream links inside a campaign's rules / page text
_LINK = re.compile(
    r"(https?://(?:www\.)?(?:twitch\.tv/[A-Za-z0-9_]{3,25}|kick\.com/[A-Za-z0-9_-]{3,25}"
    r"|youtube\.com/@[A-Za-z0-9_.-]{3,30}))",
    re.I,
)
# Paths on those sites that are never a channel
_NOT_CHANNELS = {"videos", "directory", "settings", "search", "categories", "p", "watch", "about"}


# ---------------------------------------------------------------- who is watched


CLIPPED_BEFORE = "You clipped them before"


def candidates() -> list[dict]:
    """
    Every creator live alerts can be about, with their on/off switch (Telegram /alerts, dashboard):
        * creators of campaigns you JOINED that are still running   → reason = the campaign title
        * creators you clipped before (a pasted video, a recording)  → reason = CLIPPED_BEFORE
    Each: {slug, name, reason, on}. `on` is Creator.live_alerts (empty = on by default).
    Joined campaigns come first (best score first), then clipped creators by name.
    """
    with session_scope() as s:
        reason: dict[str, str] = {}
        for c in s.scalars(
            select(Campaign)
            .where(
                Campaign.joined_at.is_not(None),
                Campaign.creator_slug.is_not(None),
                Campaign.status.not_in(("gone", "ended")),  # still running
            )
            .order_by(Campaign.score.desc())
        ).all():
            reason.setdefault(c.creator_slug, c.title)  # the highest-scoring joined campaign per creator
        clipped = sorted(set(s.scalars(select(Source.creator_slug).where(Source.creator_slug.is_not(None))).all()))
        for slug in clipped:
            reason.setdefault(slug, CLIPPED_BEFORE)
        rows = {c.slug: c for c in s.scalars(select(Creator).where(Creator.slug.in_(reason))).all()}
        out = [
            {"slug": slug, "name": rows[slug].name, "reason": why, "on": rows[slug].live_alerts is not False}
            for slug, why in reason.items()
            if slug in rows
        ]
    # Campaign ones first (dict order already has them first), clipped ones sorted by name after
    camp = [r for r in out if r["reason"] != CLIPPED_BEFORE]
    rest = sorted((r for r in out if r["reason"] == CLIPPED_BEFORE), key=lambda r: r["name"].lower())
    return camp + rest


def watched() -> list[tuple[str, str, str]]:
    """(slug, name, reason) of the creators whose alerts are ON."""
    return [(r["slug"], r["name"], r["reason"]) for r in candidates() if r["on"]]


def set_alerts(slug: str, on: bool) -> bool:
    """Switch one creator's live alerts on/off. False if there's no such creator."""
    with session_scope() as s:
        row = s.scalar(select(Creator).where(Creator.slug == slug))
        if row is None:
            return False
        row.live_alerts = on
    return True


# ---------------------------------------------------------------- their channels


def links_in(text: str) -> list[str]:
    """Stream channel links in a piece of text (campaign rules), deduplicated, in order."""
    out: list[str] = []
    for m in _LINK.finditer(text or ""):
        url = m.group(1).rstrip("/.")
        if url.rsplit("/", 1)[-1].lower() in _NOT_CHANNELS:
            continue
        try:
            ch = parse_channel(url)
        except ValueError:
            continue
        if ch.url not in out:
            out.append(ch.url)
    return out


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def guesses(name: str) -> list[str]:
    """Channel URLs a creator called `name` most likely streams on (Twitch, Kick, YouTube)."""
    key = _compact(name)
    if len(key) < 3:
        return []
    return [f"https://www.twitch.tv/{key}", f"https://kick.com/{key}", f"https://www.youtube.com/@{key}"]


def channels_for(slug: str, *, refresh: bool = False) -> list[str]:
    """
    The creator's stream channel URLs (found once, saved in Creator.stream_channels; edit them there).
    """
    from samclips.services import avatars, creators

    with session_scope() as s:
        row = s.scalar(select(Creator).where(Creator.slug == slug))
        if row is None:
            return []
        if row.stream_channels is not None and not refresh:  # [] = looked, found none
            return list(row.stream_channels)
        name = row.name
        found: list[str] = [c.url for c in s.scalars(select(LiveChannel).where(LiveChannel.creator == slug)).all()]
        for camp in s.scalars(select(Campaign).where(Campaign.creator_slug == slug)).all():
            found += links_in(json.dumps(camp.brief or {}))
    found += creators.KNOWN_CHANNELS.get(slug, [])
    platforms_known = {parse_channel(u).platform for u in found}
    for url in guesses(name):
        platform = parse_channel(url).platform
        if platform in platforms_known:
            continue  # we already have their real channel on that platform
        if platform == "youtube":
            # Keep a guessed YouTube channel only when its name is the creator's (not someone else's)
            info = avatars._youtube_channel(url)
            if not info or not avatars._same_name(name, info[1]):
                continue
        found.append(url)
    unique = list(dict.fromkeys(found))
    with session_scope() as s:
        row = s.scalar(select(Creator).where(Creator.slug == slug))
        if row is not None:
            row.stream_channels = unique
    log.info("Stream channels of %s: %s", slug, ", ".join(unique) or "none")
    return unique


# ---------------------------------------------------------------- alert state


def _state_file():  # noqa: ANN202 - Path
    return paths.data_dir() / "campaign_watch.json"


def _load() -> dict:
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    _state_file().write_text(json.dumps(state, indent=2), encoding="utf-8")


def _recording(url: str) -> bool:
    """The live recorder already handles this channel (it's enabled on the watchlist)."""
    with session_scope() as s:
        return bool(s.scalar(select(LiveChannel.id).where(LiveChannel.url == url, LiveChannel.enabled.is_(True))))


# ---------------------------------------------------------------- the check


def check_once() -> int:
    """Check every channel of every watched creator; alert new live streams. Returns alerts sent."""
    from samclips.services.live.platforms import check_live

    state = _load()
    live_now: set[str] = set()
    sent = 0
    for slug, name, campaign in watched():
        for url in channels_for(slug):
            ch = parse_channel(url)
            if _recording(ch.url):
                live_now.add(ch.url)  # being recorded → keep its entry (no second alert for this stream)
                continue
            try:
                live = check_live(ch, get_settings().live_max_height)
            except Exception:  # one channel failing never stops the others
                log.debug("Campaign watch: check of %s failed", ch.url, exc_info=True)
                continue
            if live is None:
                continue
            live_now.add(ch.url)
            if ch.url in state:
                continue  # already alerted (or skipped) for this stream
            if _alert(ch, name, live.title, campaign, slug):
                state[ch.url] = {"slug": slug, "title": live.title, "skipped": False}
                _save(state)
                sent += 1
    # Offline again → forget it, so the next stream is a new alert
    for url in [u for u in state if u not in live_now]:
        state.pop(url)
    _save(state)
    return sent


def _alert(ch: Channel, name: str, title: str, campaign: str, slug: str = "") -> bool:
    """The Telegram message with [🔴 Record] [Skip]."""
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    text = messages.build(
        "🔴",
        f"{name} is live on {PLATFORM_NAMES.get(ch.platform, ch.platform)}",
        headline=(title or "")[:120],
        facts=[
            (
                "🎯" if campaign != CLIPPED_BEFORE else "🎬",
                f"Your campaign: {campaign}" if campaign != CLIPPED_BEFORE else campaign,
            ),
            ("🔗", ch.url),
        ],
        note="Record = record this stream, clip the best moments, send them for review.",
    )
    data = f"{ch.platform}:{ch.handle}"
    buttons = [[
        {"text": "🔴 Record", "callback_data": f"lw:{data}"[:64]},
        {"text": "Skip", "callback_data": f"lx:{data}"[:64]},
    ]]  # fmt: skip
    if slug:  # stop hearing about this creator at all (turn back on in /alerts)
        buttons.append([{"text": f"🔕 No more alerts for {name}"[:40], "callback_data": f"wt:{slug}:0"[:64]}])
    return notify(text, buttons=buttons)


# ---------------------------------------------------------------- buttons


def record(data: str) -> str:
    """Record button ("twitch:kaicenat"): watchlist for this stream + live recorder on. Returns the toast."""
    from samclips.core import control
    from samclips.services.live.watcher import add_channel

    ch = parse_channel(data)
    entry = _load().get(ch.url, {})
    slug = entry.get("slug")
    with session_scope() as s:
        niche = s.scalar(select(Creator.niche).where(Creator.slug == slug)) if slug else None
    # Alert came from a joined campaign → the recording is FOR that campaign (rules, platforms, submit)
    from samclips.services.scout.campaign_clips import campaign_for_creator

    campaign_id = campaign_for_creator(slug)
    add_channel(ch.url, niche=niche, creator=slug, once=True, campaign_id=campaign_id)
    if control.alive("live"):
        return "Recording starts within ~3 min"
    start_live_recorder()
    return "Starting the live recorder — recording within ~3 min"


def skip(data: str) -> str:
    """Skip button: no more alerts for this stream."""
    ch = parse_channel(data)
    state = _load()
    state.setdefault(ch.url, {"slug": None, "title": ""})["skipped"] = True
    _save(state)
    return "Skipped this stream"


def start_live_recorder() -> None:
    """Start `samclips live run` in its own window (Windows) / in the background."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(  # noqa: S603 - our own CLI, fixed arguments
        [sys.executable, "-m", "samclips", "live", "run"], cwd=str(ENV_FILE.parent), creationflags=flags
    )
    log.info("Started the live recorder (Record button)")


# ---------------------------------------------------------------- background thread


def start_thread() -> threading.Thread:
    """Run check_once() every `campaign_watch_sec` seconds (0 = off) until the process ends."""
    from samclips.core import control

    def loop() -> None:
        stop = threading.Event()
        while True:
            every = get_settings().campaign_watch_sec
            if every > 0 and not control.is_paused():
                try:
                    check_once()
                except Exception:
                    log.exception("Campaign live watch failed")
            stop.wait(max(30, every or 120))

    thread = threading.Thread(target=loop, name="campaign-watch", daemon=True)
    thread.start()
    return thread
