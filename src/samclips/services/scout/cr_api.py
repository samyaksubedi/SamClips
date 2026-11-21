"""
scout/cr_api.py — Content Rewards' own campaign data, read while its Discover page loads.

The Discover page fills itself from JSON (…/api/campaign/campaigns/discover…). Campaign Scout
already opens that page in the logged-in hub browser; we just keep a copy of those answers
(nothing extra is requested). Each campaign there has the exact numbers the cards round or hide:

    name, organizationName, description, payoutType (cpm | pool), cpmMaxRateCents, budgetCents,
    metrics.budgetSpentCents, metrics.creatorCount (= clippers), platforms, launchDate, banner,
    requiresApplication

    campaigns_in(json)  → the campaign objects inside one answer (any nesting)
    fields(item)        → our Campaign fields (exact numbers) — used over Claude's reading of the cards
    line(item)          → one text line for Claude (creator / tags / kind / gambling still come from Claude)
"""

from datetime import datetime

BASE = "https://contentrewards.com/c/campaigns/"
# Card pictures are served through Content Rewards' image CDN (same URL the page uses)
CDN = "https://crusercontent.com/cdn-cgi/image/width=384,quality=75,format=auto,onerror=redirect/"
PLATFORMS = {"instagram": "Instagram", "tiktok": "TikTok", "youtube": "YouTube", "x": "X", "facebook": "Facebook"}


def campaigns_in(obj) -> list[dict]:  # noqa: ANN001 - parsed JSON
    """Every campaign object inside a Discover API answer (lists, {"data": …}, rows, groups)."""
    out: list[dict] = []
    if isinstance(obj, dict):
        if obj.get("id") and obj.get("name") and ("budgetCents" in obj or "payoutType" in obj):
            out.append(obj)
        for value in obj.values():
            if isinstance(value, (dict, list)):
                out.extend(campaigns_in(value))
    elif isinstance(obj, list):
        for value in obj:
            out.extend(campaigns_in(value))
    return out


def url_of(item: dict) -> str:
    return BASE + item["id"]


def _date(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def fields(item: dict) -> dict:
    """Exact campaign fields from one API object (None = not given)."""
    metrics = item.get("metrics") or {}
    cents = lambda v: round(v / 100, 2) if isinstance(v, (int, float)) else None  # noqa: E731
    pool = item.get("payoutType") == "pool"
    budget = cents(item.get("budgetCents"))
    banner = item.get("banner") or ""
    return {
        "url": url_of(item),
        "title": (item.get("name") or "").strip(),
        "organizer": item.get("organizationName"),
        "description": (item.get("description") or "").strip() or None,
        "pay_model": "pool" if pool else ("cpm" if item.get("payoutType") == "cpm" else None),
        "rate_per_1k": None if pool else cents(item.get("cpmMaxRateCents") or item.get("primaryPayoutCents")),
        "pool_usd": budget if pool else None,
        "budget_usd": None if pool else budget,
        "spent_usd": None if pool else cents(metrics.get("budgetSpentCents")),
        "clippers": metrics.get("creatorCount"),
        "platforms": [PLATFORMS.get(p, p.title()) for p in item.get("platforms") or []],
        "status": "application" if item.get("requiresApplication") else "open",
        "launched_at": _date(item.get("launchDate") or item.get("listedAt") or item.get("createdAt")),
        "image_url": (banner if banner.startswith("http") else CDN + banner) if banner else None,
    }


def line(item: dict) -> str:
    """A compact card line for Claude (creator, tags, kind and gambling are read from it)."""
    f = fields(item)
    pay = f"${f['pool_usd']:,.0f} pool" if f["pool_usd"] else (f"${f['rate_per_1k']}/1K" if f["rate_per_1k"] else "")
    budget = f"${f['spent_usd'] or 0:,.0f} / ${f['budget_usd']:,.0f}" if f["budget_usd"] else ""
    parts = [
        f["url"],
        f"{f['organizer'] or ''} · {f['title']}",
        " ".join((f["description"] or "").split())[:220],  # one line: descriptions contain line breaks
        pay,
        budget,
        f"clippers: {f['clippers']}" if f["clippers"] is not None else "",
        ", ".join(f["platforms"]),
        "application required" if f["status"] == "application" else "",
    ]
    return " | ".join(p for p in parts if p)
