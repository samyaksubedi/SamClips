"""
scout/sites.py — the clipping sites Campaign Scout reads (all logged in inside the `hub` bot browser).

How each list page is read (checked 2026-11-20):
    links  every campaign card is a link → "URL | card text" lines (Content Rewards: /c/campaigns/<id>)
    text   the page renders the cards without links → the page's visible text (Vyro, Clipster,
           Promote.fun, Clipstake); Claude reads the cards out of it

`fee` = the site's cut of what you earn (for "pay after fees"): Content Rewards 10 % of CPM/pool,
Clipster 5 % of withdrawals, Vyro / Promote.fun / Clipstake none stated.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    """One clipping site's campaign list page."""

    key: str
    name: str
    url: str
    mode: str  # links | text
    fee: float  # share of earnings the site keeps
    link_prefix: str = ""  # for mode=links: hrefs of campaign cards start with this
    base: str = ""  # to turn relative hrefs into full URLs


SITES = [
    Site(
        "contentrewards", "Content Rewards", "https://contentrewards.com/c/discover", "links", 0.10,
        link_prefix="/c/campaigns/", base="https://contentrewards.com",
    ),
    Site("vyro", "Vyro", "https://vyro.com/campaigns", "text", 0.0),
    Site("clipster", "Clipster", "https://www.clipster.com/discover", "text", 0.05),
    Site("promotefun", "Promote.fun", "https://www.promote.fun/campaigns", "text", 0.0),
    Site("clipstake", "Clipstake", "https://app.clipstake.com/marketplace", "text", 0.0),
]  # fmt: skip

BY_KEY = {s.key: s for s in SITES}
