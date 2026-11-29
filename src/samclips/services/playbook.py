"""
services/playbook.py — ONE playbook per creator: what works for them, learned and used (PLAN F).

The pieces existed apart (Viral Index notes, reject reasons, our best / worst hooks); this module adds
the numbers from our OWN posts and puts everything about one creator in one place:

    build(slug)          from our posts: median views by clip length, look, posting hour, platform;
                         from Review: approval rate + the most common reject reasons
                         → saved on Creator.playbook (+ playbook_at)
    rebuild_due()        weekly rebuild of every creator (worker, hourly check — cheap, database only)
    prompt_block(slug)   the playbook as text for Claude's moment picking (+ your own notes)
    look_weights(slug)   look name → score, for the look rotation (winners picked more often)
    view(slug)           what the creator page shows

New creators have no posts yet → empty sections; Claude then works from the niche's Viral Index notes.
Your own notes (Creator.playbook_notes, editable on the creator page) always go to Claude.
"""

import logging
import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from samclips.core.db import session_scope
from samclips.core.models import Clip, Creator, Moment, Post, Source

log = logging.getLogger(__name__)

REBUILD_EVERY = timedelta(days=7)
MIN_POSTS = 3  # a bucket needs this many posts with views before it says anything
LENGTH_BUCKETS = ((0, 20, "under 20 s"), (20, 35, "20–35 s"), (35, 50, "35–50 s"), (50, 1e9, "50 s+"))
SETTLE = timedelta(hours=24)  # posts younger than this haven't had their chance yet


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite gives naive datetimes back → UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _length_bucket(sec: float | None) -> str | None:
    """'20–35 s' etc. for a clip length."""
    if sec is None:
        return None
    for lo, hi, label in LENGTH_BUCKETS:
        if lo <= sec < hi:
            return label
    return None


def _table(groups: dict[str, list[int]]) -> list[dict]:
    """{label: [views…]} → [{label, posts, median}] best first, only labels with enough posts."""
    rows = [
        {"label": k, "posts": len(v), "median": int(statistics.median(v))}
        for k, v in groups.items() if len(v) >= MIN_POSTS
    ]  # fmt: skip
    return sorted(rows, key=lambda r: -r["median"])


def build(slug: str, now: datetime | None = None) -> dict:
    """Rebuild one creator's playbook from the database and save it. Returns it."""
    now = now or datetime.now(UTC)
    settled = (now - SETTLE).replace(tzinfo=None)
    by_len: dict[str, list[int]] = defaultdict(list)
    by_look: dict[str, list[int]] = defaultdict(list)
    by_hour: dict[str, list[int]] = defaultdict(list)
    by_platform: dict[str, list[int]] = defaultdict(list)
    with session_scope() as s:
        posts = s.execute(
            select(Post.views, Post.platform, Post.posted_at, Clip.duration_sec, Clip.look)
            .join(Clip, Clip.id == Post.clip_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .join(Source, Source.id == Moment.source_id)
            .where(Source.creator_slug == slug, Post.status == "posted", Post.views.is_not(None),
                   Post.posted_at <= settled)
        ).all()  # fmt: skip
        for views, platform, posted_at, duration, look in posts:
            if (b := _length_bucket(duration)) is not None:
                by_len[b].append(views)
            by_look[look or "clipper's own"].append(views)
            local = _utc(posted_at).astimezone()  # the laptop's time zone (how the user reads hours)
            by_hour[f"{local.hour:02d}:00"].append(views)
            by_platform[platform].append(views)
        # Review: how many of this creator's clips get approved, and why the others don't
        reviewed = s.execute(
            select(Clip.status, Clip.reject_reason)
            .join(Moment, Moment.id == Clip.moment_id)
            .join(Source, Source.id == Moment.source_id)
            .where(Source.creator_slug == slug, Clip.status.in_(("approved", "rejected")))
        ).all()
        approved = sum(1 for st, _ in reviewed if st == "approved")
        reasons = Counter((r or "").strip().lower() for st, r in reviewed if st == "rejected" and (r or "").strip())
        data = {
            "posts": len(posts),
            "length": _table(by_len),
            "looks": _table(by_look),
            "hours": _table(by_hour),
            "platforms": _table(by_platform),
            "approval": {"reviewed": len(reviewed), "approved": approved,
                         "rate": round(approved / len(reviewed), 2) if reviewed else None},
            "reject_reasons": [{"reason": r, "times": n} for r, n in reasons.most_common(5)],
            "built_at": now.isoformat(),
        }  # fmt: skip
        creator = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        if creator is not None:
            creator.playbook, creator.playbook_at = data, now
    return data


def rebuild_due(now: datetime | None = None) -> int:
    """Rebuild playbooks older than a week (or never built). Returns how many were rebuilt."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        due = [
            c.slug for c in s.scalars(select(Creator)).all()
            if c.playbook_at is None or now - _utc(c.playbook_at) >= REBUILD_EVERY
        ]  # fmt: skip
    for slug in due:
        try:
            build(slug, now)
        except Exception:  # one broken creator never stops the others
            log.exception("Playbook for %s failed", slug)
    if due:
        log.info("Creator playbooks rebuilt: %d", len(due))
    return len(due)


def _saved(slug: str) -> tuple[dict, str]:
    """(playbook data, your notes) for a creator — empty when unknown."""
    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        return (dict(c.playbook or {}), c.playbook_notes or "") if c else ({}, "")


def look_weights(slug: str) -> dict[str, float] | None:
    """Look name → median views (relative), from the playbook; None = not enough data to judge."""
    data, _notes = _saved(slug)
    looks = [r for r in data.get("looks") or [] if r["label"] != "clipper's own"]
    if len(looks) < 2:
        return None
    best = max(r["median"] for r in looks) or 1
    return {r["label"]: r["median"] / best for r in looks}


def prompt_block(slug: str | None) -> str | None:
    """The creator's playbook as text for Claude (None = nothing known yet)."""
    if not slug:
        return None
    data, notes = _saved(slug)
    lines = []
    if notes.strip():
        lines.append(f"Notes from the user (always follow): {notes.strip()}")
    if data.get("length"):
        best = data["length"][0]
        lines.append(f"Clip length that does best for this creator: {best['label']} "
                     f"(median {best['median']:,} views over {best['posts']} posts)")  # fmt: skip
        if len(data["length"]) > 1:
            worst = data["length"][-1]
            lines.append(f"Weakest length: {worst['label']} (median {worst['median']:,} views)")
    rate = (data.get("approval") or {}).get("rate")
    if rate is not None:
        lines.append(f"The reviewer approves {rate:.0%} of this creator's clips")
    for r in data.get("reject_reasons") or []:
        lines.append(f"Often rejected because: {r['reason']} ({r['times']}×)")
    # Viral signature from the clips you handed in (PLAN H)
    from samclips.services import viral

    signature = viral.signature_text(slug)
    if not lines:
        return signature
    block = "## Creator playbook (from our own posts and reviews)\n" + "\n".join(f"- {x}" for x in lines)
    return f"{block}\n\n{signature}" if signature else block


def view(slug: str) -> dict:
    """Creator page: the playbook data + your notes + when it was built."""
    data, notes = _saved(slug)
    return {"data": data, "notes": notes}


def set_notes(slug: str, notes: str) -> None:
    """Save your own notes for this creator (they go to Claude with every video of them)."""
    with session_scope() as s:
        c = s.scalars(select(Creator).where(Creator.slug == slug)).first()
        if c is None:
            raise ValueError(f"No creator {slug!r}")
        c.playbook_notes = notes.strip()[:2000]
