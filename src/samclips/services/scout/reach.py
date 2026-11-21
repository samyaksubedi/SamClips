"""
scout/reach.py — Reach Clipping's own campaign pages, as extra rules for the brief reader.

Reach (reachclipping.com) is an agency that runs many Content Rewards campaigns (Kai Cenat, Lacy,
Clix, YourRAGE …). Its own page per campaign has MORE rules than the Content Rewards page:
minimum views (MVR), audience countries, required hashtags, account advice, "one strike" rules.

    rules_page(title, organizer, page_text) → (url, text) of the matching Reach page, or None

How the page is found (plain HTTP, no browser, no login — the pages are public HTML):
    1. a reachclipping.com link on the campaign page itself → that page
    2. else the list at reachclipping.com/campaigns (cached 1 h): each card's text is compared
       with our campaign title (shared words + the money amount) → the best match, if close enough
Only tried for campaigns run by Reach (organizer "Reach", or the page mentions reachclipping.com).
"""

import html
import logging
import re
import time

import httpx

log = logging.getLogger(__name__)

BASE = "https://reachclipping.com"
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SamClips/0.1"}
_LINK = re.compile(r"https?://(?:www\.)?reachclipping\.com/([A-Za-z0-9_-]+)")
_CARD = re.compile(r'<a[^>]+href="/([A-Za-z0-9_-]+)"[^>]*>(.*?)</a>', re.S)
MIN_MATCH = 0.6  # share of our title's words that must appear on the Reach card
_cache: dict = {"at": 0.0, "cards": []}  # the campaign list, refreshed at most once an hour


def is_reach(organizer: str | None, page_text: str) -> bool:
    """Is this campaign run by Reach?"""
    return "reach" in (organizer or "").lower() or "reachclipping.com" in page_text.lower()


def html_text(raw: str) -> str:
    """Visible text of an HTML page (scripts/styles dropped, tags removed, spaces squeezed)."""
    raw = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S | re.I)
    # Keep line structure: block tags become new lines
    raw = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", raw, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    lines = (re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines())
    return "\n".join(ln for ln in lines if ln)


def _words(text: str) -> set[str]:
    """Comparable words: lower-case, letters/digits, 3+ characters, money without $ and commas."""
    text = text.lower().replace(",", "")
    return {w for w in re.findall(r"[a-z0-9]+", text) if len(w) >= 3 or w.isdigit()} - {
        # generic words every card has (GTA campaigns are most of Reach's list) — they prove nothing
        "the", "and", "campaign", "clipping", "live", "budget", "mvr", "pool", "gta", "6", "vi",
    }  # fmt: skip


def _amounts(text: str) -> set[int]:
    """Dollar amounts written in a text: '$12,500 pool' → {12500}."""
    return {int(x.replace(",", "")) for x in re.findall(r"\$([\d,]{3,})", text)}


def match_score(title: str, card_text: str, amount: float | None = None) -> float:
    """
    Share of our title's words found on the Reach card (1.0 = all of them). When we know the
    campaign's money (pool / budget) and the card shows other amounts only, the score is halved
    (Reach runs several campaigns for the same creator: $5K weekly vs $10K dedicated).
    """
    ours = _words(title)
    if not ours:
        return 0.0
    score = len(ours & _words(card_text)) / len(ours)
    theirs = _amounts(card_text)
    if amount and theirs and int(amount) not in theirs:
        score /= 2
    return score


def best_card(title: str, cards: list[tuple[str, str]], amount: float | None = None) -> str | None:
    """The slug of the card that matches `title` best (None when nothing is close enough)."""
    scored = sorted(((match_score(title, text, amount), slug) for slug, text in cards), reverse=True)
    if scored and scored[0][0] >= MIN_MATCH:
        return scored[0][1]
    return None


def _cards() -> list[tuple[str, str]]:
    """(slug, card text) of every campaign listed on reachclipping.com/campaigns (cached 1 h)."""
    if time.time() - _cache["at"] < 3600 and _cache["cards"]:
        return _cache["cards"]
    resp = httpx.get(f"{BASE}/campaigns", headers=_UA, timeout=20, follow_redirects=True)
    resp.raise_for_status()
    cards = [(slug, html_text(inner).replace("\n", " ")) for slug, inner in _CARD.findall(resp.text)]
    _cache.update(at=time.time(), cards=[c for c in cards if c[0] and c[1]])
    return _cache["cards"]


def rules_page(
    title: str, organizer: str | None, page_text: str, amount: float | None = None
) -> tuple[str, str] | None:
    """(url, page text) of this campaign's Reach page, or None (not Reach / not found / site down)."""
    if not is_reach(organizer, page_text):
        return None
    try:
        # 1. A direct link on the campaign page wins
        linked = [s for s in _LINK.findall(page_text) if s.lower() not in ("campaigns", "")]
        slug = linked[0] if linked else best_card(title, _cards(), amount)
        if not slug:
            log.info("No Reach page matches %r", title)
            return None
        url = f"{BASE}/{slug}"
        resp = httpx.get(url, headers=_UA, timeout=20, follow_redirects=True)
        resp.raise_for_status()
        log.info("Reach rules page for %r: %s", title, url)
        return url, html_text(resp.text)
    except httpx.HTTPError as exc:  # the brief still works from the Content Rewards page alone
        log.warning("Reach page lookup failed for %r: %s", title, exc)
        return None
