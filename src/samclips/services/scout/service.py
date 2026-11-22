"""
scout/service.py — Campaign Scout (PLAN Phase 4): find, rank and alert clipping campaigns.

    scan()            visit every site in the `hub` bot browser → read campaigns → save + score → alert
    top(n)            best open campaigns for us (dashboard / CLI / Telegram)

Runs automatically every `scout_every_hours` (scheduled by the worker) or by hand
(`samclips scout run`). Read-only on the sites: it never joins, submits or clicks buttons.
Claude is only asked again for a site whose page content changed since the last scan.
"""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import func, select

from samclips import paths
from samclips.config import get_settings
from samclips.core.claude import ClaudeLimitError
from samclips.core.db import session_scope
from samclips.core.jobs import enqueue, job_handler
from samclips.core.models import Campaign
from samclips.services import creators
from samclips.services.browser.session import open_browser, pause
from samclips.services.notify import messages as msg
from samclips.services.notify.telegram import notify
from samclips.services.scout import extract
from samclips.services.scout.sites import SITES, Site

log = logging.getLogger(__name__)

# Text that means the bot browser isn't logged in to that site any more
# (not "login or register": promote.fun shows that in its menu even when logged in)
_LOGGED_OUT = ("log in to continue", "sign in to continue", "create an account to")


def scan(sites: list[Site] | None = None) -> dict:
    """Scan the sites; returns {"sites": {...}, "new": n, "alerted": n}."""
    report: dict = {"sites": {}, "new": 0, "alerted": 0}
    state = _load_state()
    # --- 1. Read every site's list page in ONE tab, then close the browser ---
    # (one tab: closing Brave's last tab quits Brave; and the browser shouldn't sit open while
    # Claude reads — that can take a minute per site)
    contents: dict[str, str] = {}
    with open_browser("hub") as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for site in sites or SITES:
            try:
                contents[site.key] = _collect(page, site)
            except Exception as exc:  # one broken site doesn't stop the others
                log.warning("Scout %s: page failed — %s", site.name, exc)
                report["sites"][site.key] = f"error: {exc}"[:200]
            pause(2, 5)
    # --- 2. Claude reads the pages that changed; save, score, alert ---
    for site in sites or SITES:
        content = contents.get(site.key)
        if content is None:
            continue
        digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
        with session_scope() as s:
            has_campaigns = bool(s.scalar(select(func.count(Campaign.id)).where(Campaign.site == site.key)))
        if state.get(site.key) == digest and has_campaigns:
            _touch(site)  # unchanged page → same campaigns still listed
            report["sites"][site.key] = "unchanged"
            continue
        try:
            campaigns = extract.extract(site, content)
            if not campaigns:
                raise RuntimeError("no campaigns extracted from the page")
        except ClaudeLimitError:
            _send_alerts()
            raise
        except Exception as exc:
            log.warning("Scout %s: reading campaigns failed — %s", site.name, exc)
            report["sites"][site.key] = f"error: {exc}"[:200]
            continue
        new = _save(site, campaigns)
        state[site.key] = digest
        _save_state(state)
        report["sites"][site.key] = f"{len(campaigns)} campaigns, {new} new"
        report["new"] += new
    failed = [key for key, value in report["sites"].items() if value.startswith("error:")]
    if failed or not report["sites"]:
        _send_alerts()
        raise RuntimeError(f"Campaign scan incomplete; failed sites: {', '.join(failed) or 'none scanned'}")
    # --- 3. Creators + pictures first, so the alerts can show them ---
    from samclips.services import avatars
    from samclips.services.scout import pictures

    creators.sync()  # strong new campaigns → their creators appear on the Creators page
    pictures.sync()  # campaign card pictures → saved locally (some sites' picture links expire)
    avatars.sync()  # creator profile pictures (missing ones; YouTube tried once per creator)
    report["alerted"] = _send_alerts()
    log.info("Scout done: %s", report)
    return report


@job_handler("scout_campaigns")
def scout_job(_payload: dict) -> None:
    """Background job (queued every `scout_every_hours` by the worker, or from the dashboard)."""
    scan()  # also syncs creators + pictures and sends the alerts


def schedule_if_due() -> bool:
    """Queue a scan when the last one is older than `scout_every_hours` (and none is waiting)."""
    from samclips.core.models import Job

    every = get_settings().scout_every_hours
    if every <= 0:
        return False
    f = _state_file()
    if f.exists() and (datetime.now(UTC).timestamp() - f.stat().st_mtime) < every * 3600:
        return False
    with session_scope() as s:
        waiting = s.scalar(
            select(Job.id).where(Job.type == "scout_campaigns", Job.status.in_(("queued", "running"))).limit(1)
        )
    if waiting:
        return False
    enqueue("scout_campaigns", {}, priority=5)
    # Touch the state file so a failing scan doesn't get re-queued every minute
    _save_state(_load_state())
    return True


# Sort orders for the campaign lists (dashboard + Telegram /campaigns): key → (label, ORDER BY)
SORTS = {
    "score": "Best fit",
    "new": "Newest",
    "quiet": "Fewest clippers",
    "crowded": "Most clippers",
    "budget": "Biggest budget / pool",
    "pay": "Highest $ per 1K",
}


def _order(sort: str):  # noqa: ANN202 - SQLAlchemy order_by clauses
    """ORDER BY for one of SORTS (unknown numbers last; ties → best fit)."""
    from sqlalchemy import func

    money = func.coalesce(Campaign.pool_usd, Campaign.budget_usd)
    return {
        "new": (func.coalesce(Campaign.launched_at, Campaign.first_seen).desc(),),
        "quiet": (Campaign.clippers.is_(None), Campaign.clippers.asc()),
        "crowded": (Campaign.clippers.is_(None), Campaign.clippers.desc()),
        "budget": (money.is_(None), money.desc()),
        "pay": (Campaign.rate_per_1k.is_(None), Campaign.rate_per_1k.desc()),
    }.get(sort, ()) + (Campaign.score.desc(),)


def top(n: int = 20, site: str | None = None, creator: str | None = None, sort: str = "score") -> list[Campaign]:
    """Currently listed campaigns (gambling hidden), best fit first — or by `sort` (see SORTS)."""
    with session_scope() as s:
        q = select(Campaign).where(
            Campaign.status != "gone", Campaign.gambling.is_(False), Campaign.left_at.is_(None)  # left = gone for us
        )
        if site:
            q = q.where(Campaign.site == site)
        if creator:
            q = q.where(Campaign.creator_slug == creator)
        rows = s.scalars(q.order_by(*_order(sort)).limit(n)).all()
        s.expunge_all()
        return rows


def joined() -> list[tuple[Campaign, dict]]:
    """
    The campaigns you joined (newest first), each with its progress — for the dashboard Campaigns page
    and Telegram /campaigns: videos made for it, clips (waiting / approved), posts (scheduled / live),
    submissions (submitted / to do by hand), views, whether we can post it at all (`usable`), and
    the rules' blockers / required tags / deadline.
    """
    from collections import Counter

    from samclips.core.models import Clip, Moment, Post, Source, Submission
    from samclips.services.pipeline import load_options
    from samclips.services.posting.scheduler import usable_campaign

    with session_scope() as s:
        rows = s.scalars(
            select(Campaign).where(Campaign.joined_at.is_not(None)).order_by(Campaign.joined_at.desc())
        ).all()
        ids = {c.id for c in rows}
        # Videos made for a campaign: their options live in sources/<id>/options.json
        videos: dict[int, Counter] = {cid: Counter() for cid in ids}
        source_campaign: dict[int, int] = {}
        for sid, status in s.execute(select(Source.id, Source.status)).all():
            cid = int(load_options(sid).get("campaign_id") or 0)
            if cid in ids:
                videos[cid][status] += 1
                source_campaign[sid] = cid
        clips: dict[int, Counter] = {cid: Counter() for cid in ids}
        if source_campaign:
            for sid, status in s.execute(
                select(Moment.source_id, Clip.status)
                .join(Clip, Clip.moment_id == Moment.id)
                .where(Moment.source_id.in_(source_campaign))
            ).all():
                clips[source_campaign[sid]][status] += 1
        posts: dict[int, Counter] = {cid: Counter() for cid in ids}
        views: Counter = Counter()
        for cid, status, v in s.execute(
            select(Post.campaign_id, Post.status, Post.views).where(Post.campaign_id.in_(ids))
        ).all():
            posts[cid][status] += 1
            views[cid] += v or 0
        subs: dict[int, Counter] = {cid: Counter() for cid in ids}
        for cid, status in s.execute(
            select(Submission.campaign_id, Submission.status).where(Submission.campaign_id.in_(ids))
        ).all():
            subs[cid][status] += 1
        s.expunge_all()
    out = []
    for c in rows:
        brief = c.brief or {}
        v, cl, p, sb = videos[c.id], clips[c.id], posts[c.id], subs[c.id]
        out.append((c, {
            "joined_at": c.joined_at.isoformat(),
            "usable": usable_campaign(c.id),  # False = e.g. X only — nothing we can post
            "blockers": [b.get("rule") for b in brief.get("blockers") or [] if b.get("rule")],
            "required_tags": brief.get("required_tags") or [],
            "deadline": brief.get("deadline"),
            "min_views_per_clip": brief.get("min_views_per_clip"),
            "progress": {
                "videos": sum(v.values()),
                "videos_working": sum(n for st, n in v.items() if st not in ("done", "failed", "skipped")),
                "clips_waiting": cl["pending_review"],
                "clips_approved": cl["approved"],
                "posts_scheduled": p["scheduled"] + p["posting"],
                "posts_live": p["posted"],
                "submitted": sb["submitted"],
                "submit_by_hand": sb["manual"] + sb["pending"] + sb["failed"],
                "views": int(views[c.id]),
            },
        }))  # fmt: skip
    return out


# ---------------------------------------------------------------- page collection


def _collect(page, site: Site) -> str:  # noqa: ANN001 - Playwright Page (one tab reused for all sites)
    """
    Read the site's list page + its extra pages ("See all" rows) and merge them: a campaign seen
    on several pages is kept once (links mode: by its URL; text mode: pages are simply joined).
    """
    from samclips.services.scout import cr_api

    answers: list = []

    def keep_json(resp) -> None:  # noqa: ANN001 - Playwright Response
        # Content Rewards fills its Discover page from …/api/campaign/campaigns/discover… → keep a copy
        if "/api/campaign/campaigns/discover" in resp.url:
            try:
                answers.append(resp.json())
            except Exception:  # not JSON / body gone — the card text still covers it
                pass

    if site.key == "contentrewards":
        page.on("response", keep_json)
    try:
        parts = [_collect_page(page, site, site.url)]
        for url in site.extra_urls:
            try:
                parts.append(_collect_page(page, site, url))
            except Exception:  # an extra page failing never loses the main one
                log.warning("Scout %s: extra page %s failed", site.name, url, exc_info=True)
    finally:
        if site.key == "contentrewards":
            page.remove_listener("response", keep_json)
    if site.mode != "links":
        return "\n\n".join(parts)
    # The site's own data first (exact numbers, every campaign incl. ones without card text) …
    api_lines, api_urls = [], set()
    for answer in answers:
        for item in cr_api.campaigns_in(answer):
            url = cr_api.url_of(item)
            if url in api_urls:
                continue  # the same campaign is in several rows (Trending, GTA 6, New …)
            api_urls.add(url)
            _API[url] = cr_api.fields(item)
            api_lines.append(cr_api.line(item))
    if api_lines:
        log.info("Scout %s: %d campaigns from the site's own data", site.name, len(api_lines))
        parts.insert(0, "\n".join(api_lines))  # … then card lines for anything missing
    seen: set[str] = set()
    lines = []
    for part in parts:
        for line in part.splitlines():
            url = line.split(" | ", 1)[0]
            if url not in seen:
                seen.add(url)
                lines.append(line)
    return "\n".join(lines)


def _collect_page(page, site: Site, url: str) -> str:  # noqa: ANN001 - Playwright Page
    """Open one list page like a person (scroll until nothing new loads) and read it."""
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    pause(5, 8)
    last = 0
    for _ in range(8):  # scroll to load lazy cards, stop when the page stops growing
        height = page.evaluate("document.body.scrollHeight")
        if height == last:
            break
        last = height
        page.mouse.wheel(0, 2500)
        pause(1.5, 3)
    body = page.inner_text("body")
    if any(p in body.lower()[:3000] for p in _LOGGED_OUT):
        notify(msg.scout_logged_out(site.name), key=f"scout_logout_{site.key}", cooldown_sec=12 * 3600)
        raise RuntimeError("logged out")
    # Pictures whose alt text is the campaign title (Clipster's cards have no links) → matched by title
    titled = page.evaluate(
        "() => [...document.querySelectorAll('img')]"
        ".filter(i => (i.naturalWidth || i.width) >= 100 && i.alt && !/logo|cover|avatar|profile/i.test(i.alt))"
        ".map(i => [i.alt, i.currentSrc || i.src])"
    )
    _IMAGES_BY_TITLE.update({_norm(alt): src for alt, src in titled})
    if site.mode == "links":
        links = page.evaluate(
            # card text + "clippers: N" when the card shows a 👥 people icon with a number next to it
            # (Content Rewards: <img src=".../people-14.svg"><span>832</span>) — the count of clippers
            # Cards whose text is drawn outside the link (Content Rewards' ranked rows) have only an
            # aria-label "7. $9,000 Jason Pool Campaign, 3,094 creators" → that is used as the text
            "(p) => [...document.querySelectorAll(`a[href^='${p}']`)].map(a => {"
            "  const label = (a.getAttribute('aria-label') || '').trim();"
            "  let text = a.innerText.trim().replace(/\\s+/g, ' ');"
            "  if (text.length < 8 && label.length >= 8) text = label;"
            "  const ic = a.querySelector(\"img[src*='people'], img[src*='users']\");"
            "  let n = ic && ic.parentElement ? (ic.parentElement.textContent || '').trim() : '';"
            "  const m = label.match(/([0-9][0-9.,]*[KkMm]?) (creators|clippers)/);"
            "  if (!n && m) n = m[1];"
            "  return [a.getAttribute('href'), n ? text + ' | clippers: ' + n : text]; })",
            site.link_prefix,
        )
        # Each card's picture (the large one; the 32-px one is the agency logo) → saved with the campaign
        pics = page.evaluate(
            "(p) => Object.fromEntries([...document.querySelectorAll(`a[href^='${p}']`)]"
            ".filter(a => !a.getAttribute('href').includes('?')).map(a => {"
            "  let box = a;"
            "  for (let k = 0; k < 3 && box.parentElement && !box.querySelector('img'); k++) box = box.parentElement;"
            "  const big = [...box.querySelectorAll('img')].find(i => (i.naturalWidth || i.width) >= 100);"
            "  return [a.getAttribute('href').split('?')[0], big ? (big.currentSrc || big.src) : null]; }))",
            site.link_prefix,
        )
        for h, src in pics.items():
            if src:
                _IMAGES.setdefault(site.base + h, src)  # first page / first card wins
        seen: set[str] = set()
        lines = []
        for href, text in links:
            if "group=" in href:
                continue  # a group banner ("Reach GTA 6 campaigns $37,500+") — its campaigns have own cards
            url = site.base + href.split("?")[0]
            # skip bare buttons ("View campaign"); Promote.fun cards are short ("$4,000.00 $2.00 Music")
            if text and len(text) >= 8 and text.lower() not in _BUTTONS and url not in seen:
                seen.add(url)
                lines.append(f"{url} | {text}")
        return "\n".join(lines)
    return body


# ---------------------------------------------------------------- saving


def _key(site: Site, c: dict) -> str:
    """Stable id of a campaign: its URL, or site + title when the site gives no links."""
    return (c.get("url") or f"{site.key}:{c.get('title', '').strip().lower()}")[:300]


_IMAGES: dict[str, str] = {}  # campaign URL → card picture (filled while reading the list page)
_API: dict[str, dict] = {}  # campaign URL → exact fields from the site's own JSON (Content Rewards, cr_api.py)
_IMAGES_BY_TITLE: dict[str, str] = {}  # normalised picture alt text (= campaign title) → picture
_BUTTONS = {"view campaign", "view details", "join campaign", "learn more", "see more"}


def _norm(text: str) -> str:
    """'Tradeit.gg [CS2]  8' → 'tradeit.gg [cs2] 8' (for matching titles to picture alt texts)."""
    return " ".join((text or "").lower().split())


def _readable_title(c: dict) -> str:
    """
    Cards without a name (Promote.fun) get their link's last part as title: make it readable —
    'the-weeknd' → 'The Weeknd'; a random id ('jx7egmfpcpr62s2c…') → 'Movie campaign' (from its tags/kind).
    """
    title = c["title"].strip()
    slug = (c.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
    if not slug or title.lower() != slug.lower():
        return title
    if re.fullmatch(r"[a-z0-9]{16,}", slug):  # random id
        topic = (c.get("tags") or [c.get("kind") or ""])[0]
        return f"{topic.capitalize()} campaign".strip() if topic else "Campaign"
    return slug.replace("-", " ").replace("_", " ").title()


def _picture(url: str | None, title: str) -> str | None:
    """The card picture of a campaign: by its link, else by its title."""
    return _IMAGES.get(url or "") or _IMAGES_BY_TITLE.get(_norm(title))


def _save(site: Site, campaigns: list[dict]) -> int:
    """Upsert the site's campaigns, mark vanished ones "gone". Returns the new count."""
    settings = get_settings()
    now = datetime.now(UTC)
    new = 0
    # Exact fields from the site's own data (Content Rewards) win over Claude's reading of the cards
    exact = {u: f for u, f in _API.items() if site.base and u.startswith(site.base)}
    read_urls = set()
    for c in campaigns:
        f = exact.get(c.get("url") or "")
        if f:
            c.update({k: v for k, v in f.items() if v is not None and v != []})
        read_urls.add(c.get("url"))
    for url, f in exact.items():  # in the data but missed by Claude → still saved (creator/tags unknown)
        if url not in read_urls and f.get("title"):
            campaigns.append({"kind": "clipping", "gambling": False, "tags": [], **f})
    with session_scope() as s:
        existing = {c.key: c for c in s.scalars(select(Campaign).where(Campaign.site == site.key)).all()}
        seen: set[str] = set()
        for c in campaigns:
            if not c.get("title"):
                continue
            key = _key(site, c)
            if key in seen:
                continue
            seen.add(key)
            gambling = extract.is_excluded(c, settings.scout_exclude)
            row = existing.get(key)
            # Rules we already read that SamClips can't follow (watermark, a set song …) lower the score
            c["blockers"] = len(((row.brief or {}) if row else {}).get("blockers") or [])
            points, why = extract.score(c, site, settings.scout_niches)
            if row is None:
                row = Campaign(site=site.key, key=key, first_seen=now)
                s.add(row)
                new += 1
            row.title = _readable_title(c)[:500]
            row.creator, row.organizer = c.get("creator"), c.get("organizer")
            row.kind, row.pay_model = c.get("kind", "other"), c.get("pay_model", "other")
            row.rate_per_1k, row.pool_usd = c.get("rate_per_1k"), c.get("pool_usd")
            row.budget_usd, row.spent_usd = c.get("budget_usd"), c.get("spent_usd")
            # How many clippers joined (competition); keep the last known number if the card hides it
            row.clippers = c.get("clippers") if c.get("clippers") is not None else row.clippers
            row.platforms, row.tags = c.get("platforms") or [], c.get("tags") or []
            row.gambling, row.status = gambling, c.get("status", "open")
            row.url = c.get("url") or site.url
            row.age_text = c.get("age_text")
            row.creator_slug = creators.match(" ".join(x for x in (c.get("creator"), c.get("title")) if x))
            row.image_url = c.get("image_url") or _picture(row.url, row.title) or row.image_url
            row.description = c.get("description") or row.description
            row.launched_at = c.get("launched_at") or row.launched_at
            row.score, row.score_why = (0.0, "excluded (gambling)") if gambling else (points, why)
            row.last_seen = now
        # Not listed any more → gone (kept for history)
        for key, row in existing.items():
            if key not in seen and row.status != "gone":
                row.status = "gone"
        s.flush()
        return new


def _send_alerts() -> int:
    """
    One Telegram alert per strong new campaign: a picture card (banner + creator picture + pay chips),
    the details as caption, and buttons: Read rules · Join · Open on the site. At most 5 per site per scan.
    """
    from samclips.services import avatars
    from samclips.services.notify.cards import campaign_card
    from samclips.services.notify.telegram import notify_photo
    from samclips.services.scout import pictures

    with session_scope() as s:
        pending = s.scalars(select(Campaign).where(
            Campaign.alerted.is_(False), Campaign.gambling.is_(False), Campaign.status == "open",
            Campaign.left_at.is_(None),
            Campaign.score >= get_settings().scout_alert_min_score,
        ).order_by(Campaign.score.desc(), Campaign.id)).all()  # best first → the 5 sent are the strongest
        alerts = [(next((site for site in SITES if site.key == row.site), None), row.id) for row in pending]
    per_site: dict[str, list[int]] = {}
    for site, cid in alerts:
        if site is not None:
            per_site.setdefault(site.key, []).append(cid)
    sent = 0
    for site, cid in alerts:
        if site is None:
            continue
        if cid not in per_site[site.key][:5]:  # never flood the phone
            continue
        with session_scope() as s:
            row = s.get(Campaign, cid)
            s.expunge(row)
        text = msg.campaign(site.name, site.fee, row)
        # Rules / Join are handled by notify/review_bot.py; the link button opens the campaign on the site
        buttons = [
            [{"text": "📋 Read rules", "callback_data": f"cb:{cid}"}, {"text": "✅ Join", "callback_data": f"cj:{cid}"}]
        ]
        if (row.url or "").startswith("http"):
            buttons.append([{"text": f"🌐 Open on {site.name}", "url": row.url}])
        try:
            banner = pictures._saved(row.image_url) if row.image_url else None
            avatar = avatars.file_for(row.creator_slug) if row.creator_slug else None
            card = campaign_card(row, site.name, banner, avatar)
            ok = notify_photo(card, text, buttons=buttons)
            card.unlink(missing_ok=True)
            if not ok:
                ok = notify(text, buttons=buttons)
        except Exception as exc:  # drawing failed → plain text alert rather than none
            log.warning("Campaign card failed (%s), sending text", exc)
            ok = notify(text, buttons=buttons)
        sent += ok
        if ok:
            with session_scope() as s:
                s.get(Campaign, cid).alerted = True
    # --- Overflow: one "N more" message, then count those as alerted ---
    # (otherwise every scan would send the next 5 + another "more" message until the backlog drains)
    for key, ids in per_site.items():
        overflow = ids[5:]
        if overflow and notify(msg.campaigns_more(len(overflow), next(x.name for x in SITES if x.key == key))):
            with session_scope() as s:
                for cid in overflow:
                    s.get(Campaign, cid).alerted = True
    return sent


def _touch(site: Site) -> None:
    """Page unchanged → its listed campaigns are still there (pictures refreshed too)."""
    with session_scope() as s:
        for row in s.scalars(select(Campaign).where(Campaign.site == site.key, Campaign.status != "gone")).all():
            row.last_seen = datetime.now(UTC)
            row.image_url = _picture(row.url, row.title) or row.image_url


def _state_file():  # noqa: ANN202
    return paths.data_dir() / "scout_state.json"


def _load_state() -> dict:
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    _state_file().write_text(json.dumps(state, indent=2), encoding="utf-8")
