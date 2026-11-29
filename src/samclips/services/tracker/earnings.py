"""
tracker/earnings.py — what our posts have earned (estimated) and what was actually paid.

Estimated, per post made for a campaign:
    CPM campaigns   views / 1000 × rate per 1K × (1 − site fee), capped at the brief's
                    "max pay per clip"; nothing below the brief's "min views per clip";
                    nothing if the campaign REJECTED the submission
    pool campaigns  not estimated (the pool is split at the end) → counted as "pool views"
Paid = Payout rows the user typed in (dashboard Stats page or `samclips earnings add`).
"""

from dataclasses import dataclass, field

from sqlalchemy import func, select

from samclips.core.db import session_scope
from samclips.core.models import Campaign, Payout, Post, Submission
from samclips.services.scout.sites import BY_KEY


@dataclass
class CampaignEarnings:
    """One campaign's numbers."""

    campaign_id: int
    title: str
    site: str
    pay_model: str
    posts: int = 0
    views: int = 0
    estimated_usd: float = 0.0


@dataclass
class Summary:
    """All earnings at a glance."""

    estimated_usd: float = 0.0
    paid_usd: float = 0.0
    pool_views: int = 0  # views on pool campaigns (paid when the pool ends)
    campaigns: list[CampaignEarnings] = field(default_factory=list)


def estimate_post(views: int, rate_per_1k: float | None, fee: float, brief: dict | None, rejected: bool) -> float:
    """Estimated pay for one post on a CPM campaign (see module docstring)."""
    if rejected or not rate_per_1k or views <= 0:
        return 0.0
    brief = brief or {}
    min_views = brief.get("min_views_per_clip")
    if min_views and views < float(min_views):
        return 0.0
    # Views past the campaign's per-video cap don't count (logo campaigns often have one, PLAN L)
    max_views = brief.get("max_views_per_video")
    if max_views:
        views = min(views, int(max_views))
    usd = views / 1000 * rate_per_1k * (1 - fee)
    cap = brief.get("max_pay_per_clip")
    if cap:
        usd = min(usd, float(cap))
    return round(usd, 2)


def summary() -> Summary:
    """Estimated + paid earnings, per campaign (biggest first)."""
    out = Summary()
    with session_scope() as s:
        # Posted posts made for a campaign, with the campaign's review verdict (if the site gave one)
        rows = s.execute(
            select(Post.id, Post.campaign_id, Post.views, Submission.review_status)
            .outerjoin(Submission, Submission.post_id == Post.id)
            .where(Post.status == "posted", Post.campaign_id.is_not(None))
        ).all()
        camps = {c.id: c for c in s.scalars(select(Campaign).where(Campaign.id.in_({r[1] for r in rows}))).all()}
        per: dict[int, CampaignEarnings] = {}
        seen: set[int] = set()
        for post_id, camp_id, views, review in rows:
            if post_id in seen:  # a post with two submission rows counts once
                continue
            seen.add(post_id)
            camp = camps.get(camp_id)
            if camp is None:
                continue
            ce = per.setdefault(camp_id, CampaignEarnings(camp_id, camp.title, camp.site, camp.pay_model))
            ce.posts += 1
            ce.views += views or 0
            if camp.pay_model == "pool":
                out.pool_views += views or 0
                continue
            fee = BY_KEY[camp.site].fee if camp.site in BY_KEY else 0.0
            ce.estimated_usd += estimate_post(views or 0, camp.rate_per_1k, fee, camp.brief, review == "rejected")
        out.campaigns = sorted(per.values(), key=lambda c: (c.estimated_usd, c.views), reverse=True)
        out.estimated_usd = round(sum(c.estimated_usd for c in out.campaigns), 2)
        out.paid_usd = round(float(s.scalar(select(func.coalesce(func.sum(Payout.amount_usd), 0.0))) or 0.0), 2)
    return out


def add_payout(site: str, amount_usd: float, note: str = "", campaign_id: int | None = None) -> int:
    """Record money received from a site; returns the payout's id."""
    with session_scope() as s:
        p = Payout(site=site, amount_usd=amount_usd, note=note, campaign_id=campaign_id)
        s.add(p)
        s.flush()
        return p.id
