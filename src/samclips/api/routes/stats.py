"""
api/routes/stats.py — JSON for the dashboard's Stats page (PLAN 6h) + pause / resume.

    GET    /api/stats/summary        last 24 h numbers + earnings totals (same as the daily summary)
    GET    /api/stats/views?days=14  views gained per day (from the tracker's readings)
    GET    /api/stats/posts          every posted clip with its latest numbers + estimated pay
    GET    /api/stats/insights       learning loop: approval rate, reject reasons, views by type
    GET    /api/stats/earnings       estimated per campaign + payouts
    POST   /api/stats/payouts        record money received {site, amount_usd, note?, campaign_id?}
    DELETE /api/stats/payouts/{id}   remove a payout typed in by mistake
    POST   /api/stats/track          read due posts' views now (queues a tracker job)
    GET    /api/stats/heal           self-healing browser repairs
    GET    /api/control              {paused, worker_alive, live_alive}
    POST   /api/control/{pause|resume}

Thin routes: the work happens in services/tracker/*, core/control.py, browser/healing.py.
"""

from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from samclips.core import control
from samclips.core.db import session_scope
from samclips.core.models import Account, Campaign, Clip, Moment, Payout, Post, PostStat, Submission
from samclips.services.scout.sites import BY_KEY

router = APIRouter(prefix="/api")


def _iso(dt: datetime | None) -> str | None:
    """DB datetimes are naive UTC → ISO with a Z-offset for the browser."""
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat()


@router.get("/stats/summary")
def stats_summary() -> dict:
    """The daily summary's numbers (last 24 h) as JSON."""
    from samclips.services.tracker import summary

    n = summary.day_numbers()
    out = asdict(n)
    out["top_post"] = {"hook": n.top_post[0], "views": n.top_post[1], "platform": n.top_post[2]} if n.top_post else None
    out["best_campaign"] = {"title": n.best_campaign[0], "score": n.best_campaign[1]} if n.best_campaign else None
    return out


def daily_gains(readings: list[tuple[int, int, datetime]], days: int, today: datetime) -> list[dict]:
    """
    Views gained per local day from (post_id, views, taken_at) readings sorted by time.

    Each reading's growth since the post's previous reading is counted on the reading's day (the
    first reading = all views since posting). Days without readings are 0.
    """
    last: dict[int, int] = {}
    per_day: dict[str, int] = defaultdict(int)
    for pid, views, taken in readings:
        day = (taken if taken.tzinfo else taken.replace(tzinfo=UTC)).astimezone().date().isoformat()
        per_day[day] += max(0, views - last.get(pid, 0))
        last[pid] = views
    start = today.date() - timedelta(days=days - 1)
    return [
        {
            "day": (start + timedelta(days=i)).isoformat(),
            "views": per_day.get((start + timedelta(days=i)).isoformat(), 0),
        }
        for i in range(days)
    ]


@router.get("/stats/views")
def stats_views(days: int = 14) -> list[dict]:
    """Views gained per day for the last `days` days (oldest first)."""
    days = max(1, min(days, 90))
    with session_scope() as s:
        rows = s.execute(select(PostStat.post_id, PostStat.views, PostStat.taken_at).order_by(PostStat.taken_at)).all()
    return daily_gains([(r[0], r[1], r[2]) for r in rows], days, datetime.now().astimezone())


@router.get("/stats/posts")
def stats_posts(limit: int = 200) -> list[dict]:
    """Posted clips, most viewed first, with campaign + estimated pay."""
    from samclips.services.tracker.earnings import estimate_post

    with session_scope() as s:
        rows = s.execute(
            select(Post, Account.handle, Moment.hook, Clip.duration_sec)
            .join(Account, Account.id == Post.account_id)
            .join(Clip, Clip.id == Post.clip_id)
            .join(Moment, Moment.id == Clip.moment_id)
            .where(Post.status == "posted")
            .order_by(Post.views.desc().nulls_last(), Post.posted_at.desc())
            .limit(limit)
        ).all()
        camp_ids = {p.campaign_id for p, *_ in rows if p.campaign_id}
        camps = {c.id: c for c in s.scalars(select(Campaign).where(Campaign.id.in_(camp_ids))).all()}
        reviews = dict(
            s.execute(select(Submission.post_id, Submission.review_status).where(
                Submission.post_id.in_([p.id for p, *_ in rows]))).all()
        )  # fmt: skip
        out = []
        for p, handle, hook, duration in rows:
            camp = camps.get(p.campaign_id) if p.campaign_id else None
            est = None
            if camp and camp.pay_model != "pool":
                fee = BY_KEY[camp.site].fee if camp.site in BY_KEY else 0.0
                est = estimate_post(p.views or 0, camp.rate_per_1k, fee, camp.brief, reviews.get(p.id) == "rejected")
            out.append({
                "id": p.id, "clip_id": p.clip_id, "platform": p.platform, "account": handle, "hook": hook,
                "duration": duration, "posted_at": _iso(p.posted_at), "post_url": p.post_url,
                "views": p.views, "likes": p.likes, "comments": p.comments, "stats_at": _iso(p.stats_at),
                "stats_error": p.stats_error, "campaign": camp.title if camp else None,
                "review_status": reviews.get(p.id), "estimated_usd": est,
            })  # fmt: skip
    return out


@router.get("/stats/insights")
def stats_insights() -> dict:
    """Learning-loop numbers (tracker/learning.py)."""
    from samclips.services.tracker import learning

    return learning.insights()


@router.get("/stats/earnings")
def stats_earnings() -> dict:
    """Estimated earnings per campaign + every payout typed in."""
    from samclips.services.tracker import earnings

    sm = earnings.summary()
    with session_scope() as s:
        payouts = s.scalars(select(Payout).order_by(Payout.paid_at.desc())).all()
        pays = [
            {
                "id": p.id,
                "site": p.site,
                "amount_usd": p.amount_usd,
                "note": p.note,
                "campaign_id": p.campaign_id,
                "paid_at": _iso(p.paid_at),
            }  # fmt: skip
            for p in payouts
        ]
    return {
        "estimated_usd": sm.estimated_usd,
        "paid_usd": sm.paid_usd,
        "pool_views": sm.pool_views,
        "campaigns": [asdict(c) for c in sm.campaigns],
        "payouts": pays,
    }


class PayoutIn(BaseModel):
    """Body of POST /api/stats/payouts."""

    site: str = Field(min_length=1, max_length=30)
    amount_usd: float = Field(gt=0)
    note: str = ""
    campaign_id: int | None = None


@router.post("/stats/payouts")
def add_payout(body: PayoutIn) -> dict:
    """Record money received from a site."""
    from samclips.services.tracker import earnings

    return {"id": earnings.add_payout(body.site, body.amount_usd, body.note, body.campaign_id)}


@router.delete("/stats/payouts/{payout_id}")
def delete_payout(payout_id: int) -> dict:
    """Remove a payout (typed in by mistake)."""
    with session_scope() as s:
        p = s.get(Payout, payout_id)
        if p is None:
            raise HTTPException(404, "payout not found")
        s.delete(p)
    return {"ok": True}


@router.post("/stats/track")
def track_now() -> dict:
    """Queue a tracker run now (the worker reads due posts' views)."""
    from samclips.core.jobs import enqueue

    return {"job_id": enqueue("track_posts", {}, priority=10, max_attempts=1)}


@router.get("/stats/heal")
def heal_fixes() -> dict:
    """Selectors repaired by the self-healing browser scripts."""
    from samclips.services.browser import healing

    return healing.all_fixes()


@router.get("/control")
def control_state() -> dict:
    """Paused? Worker / live watcher alive?"""
    return {
        "paused": control.paused_info(),
        "worker_alive": control.alive("worker"),
        "live_alive": control.alive("live"),
    }


@router.post("/control/{action}")
def control_action(action: str) -> dict:
    """Pause or resume all automation (same as Telegram /pause /resume)."""
    if action == "pause":
        control.pause("dashboard")
    elif action == "resume":
        control.resume()
    else:
        raise HTTPException(404, "use pause or resume")
    return control_state()
