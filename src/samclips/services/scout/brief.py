"""
scout/brief.py — read a campaign's rules ("brief") and join campaigns (PLAN Phase 6b).

    read_brief(campaign_id)   hub browser opens the campaign page ("Show more" expanded) + any linked
                              Google Docs rules (fetched as plain text, no browser) + for Reach-run
                              campaigns their reachclipping.com page (scout/reach.py) → Claude → Brief
                              saved on the campaign → formatted summary to Telegram
    join(campaign_id)         clicks "Join Campaign" on the site — ONLY when the user asked (Telegram
                              button / dashboard / CLI), then reads the brief again (more unlocks)

Both run as worker jobs (they need the `hub` bot browser) — see the job handlers at the bottom.
"""

import logging
import re
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select

from samclips.core import claude
from samclips.core.db import session_scope
from samclips.core.jobs import job_handler
from samclips.core.models import Campaign
from samclips.services.browser.session import human_click, open_browser, pause
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify
from samclips.services.scout.sites import BY_KEY

log = logging.getLogger(__name__)

BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "one sentence: what to clip and where"},
        "platforms": {"type": "array", "items": {"type": "string"}},
        "required_tags": {"type": "array", "items": {"type": "string"}, "description": "#hashtags / @mentions"},
        "disclosure": {"type": ["string", "null"], "description": "e.g. '#ad' or 'paid partnership label'"},
        # Caption / hashtag / title rules the code enforces exactly (campaign_clips.apply_to_pick)
        "disclosure_type": {
            "type": ["string", "null"], "enum": ["text", "label", None],
            "description": "text = typed in the caption (#ad, #sponsored); label = a platform toggle "
                           "(paid partnership / branded content / promotional content)",
        },
        "exact_caption": {
            "type": ["string", "null"],
            "description": "ONLY when the rules give caption text to use word for word; else null",
        },
        "hashtag_policy": {
            "type": ["string", "null"], "enum": ["only_required", "required_plus_own", None],
            "description": "only_required = rules forbid any other hashtags; else required_plus_own",
        },
        "max_hashtags": {"type": ["number", "null"], "description": "most hashtags allowed, if stated"},
        "title_tags": {
            "type": "array", "items": {"type": "string"},
            "description": "#tags / words the rules require IN THE TITLE (YouTube), else empty",
        },  # fmt: skip
        "min_clip_sec": {"type": ["number", "null"]},
        "max_clip_sec": {"type": ["number", "null"]},
        "min_views_per_clip": {"type": ["number", "null"]},
        "max_pay_per_clip": {"type": ["number", "null"]},
        "qualify_total_views": {"type": ["number", "null"], "description": "pools: total views to qualify"},
        "source_videos": {"type": "array", "items": {"type": "string"}, "description": "links to footage"},
        "must_do": {"type": "array", "items": {"type": "string"}, "description": "short rules to follow"},
        "must_not": {"type": "array", "items": {"type": "string"}, "description": "short forbidden things"},
        "posts_per_day_limit": {"type": ["number", "null"]},
        # Logo campaigns (PLAN L): the brand's logo burned into a fixed corner of every clip
        "logo": {
            "type": ["object", "null"],
            "description": "ONLY when the rules REQUIRE the brand's logo / watermark on the video, else null",
            "properties": {
                "url": {"type": ["string", "null"], "description": "link to the logo file, null if not given"},
                "corner": {"type": ["string", "null"],
                           "enum": ["top_left", "top_right", "bottom_left", "bottom_right", "center", None]},
                "size_pct": {"type": ["number", "null"], "description": "logo width as % of the video width"},
            },
        },
        "max_views_per_video": {"type": ["number", "null"], "description": "views counted per clip at most"},
        "countries": {"type": "array", "items": {"type": "string"},
                      "description": "only views from these countries count (e.g. US, UK, CA, AU), else empty"},
        "submit_within_min": {"type": ["number", "null"], "description": "submit link within N minutes"},
        "language": {"type": ["string", "null"]},
        "deadline": {"type": ["string", "null"]},
        # Every file / link / reference the campaign shares (scout/resources.py marks which we use)
        "resources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "what": {"type": "string", "description": "short name, e.g. 'Example clip', 'Kick logo'"},
                    "url": {"type": ["string", "null"], "description": "its link, null if none is given"},
                    "kind": {"type": "string", "enum": ["footage", "reference_clip", "rules_doc", "asset", "sound",
                                                        "community", "form", "files", "other"]},
                    "purpose": {"type": "string", "description": "what it's for, short"},
                },
                "required": ["what", "kind", "purpose"],
            },
        },  # fmt: skip
        "blockers": {
            "type": "array",
            "description": "rules SamClips can NOT follow by itself (see CAPABILITIES)",
            "items": {
                "type": "object",
                "properties": {
                    "rule": {"type": "string", "description": "the rule, short"},
                    "why": {"type": "string", "description": "what SamClips is missing, short"},
                    "you_can": {"type": "string", "description": "what the user could do by hand, short"},
                },
                "required": ["rule", "why"],
            },
        },
    },
    "required": ["summary", "platforms", "required_tags", "must_do", "must_not", "source_videos"],
}

# What SamClips can do by itself — the rules reader compares each rule with this list
CAPABILITIES = """SamClips CAN by itself:
- download long videos / VODs from links (YouTube, Twitch, Kick, Google Drive, video files) and live streams
- cut 15–90 s vertical 9:16 clips: facecam + gameplay split, face tracking, blurred background
- burned-in word-by-word captions and a hook title text at the top
- post caption text with any #hashtags, @mentions, links in caption, and a disclosure like #ad
- post to YouTube Shorts, Instagram Reels and TikTok; submit the post link to the campaign site
- spread posts over the day, limit posts per day, keep clips within a length range
- put the campaign's OWN logo image (a shared logo file) in a fixed corner of every clip, at a given size
- post on the accounts the user already has: ONE channel "Clipped in Vice" (@clippedinvix on YouTube,
  Instagram, TikTok) — a GTA 6 / streamer clips channel
SamClips CAN NOT (yet):
- put a sticker, QR code, moving / animated overlay or channel-name text ON the video (a still logo works)
- add or use a specific song / sound / audio track, voice-over, or the platform's own sound library
- post to X/Twitter, Facebook or Snapchat; use a TikTok sound from TikTok's library
- Instagram "paid partnership" toggle, collab posts, pinned comments, editing the profile bio/link
- film original / face-cam / UGC content, reviews, or anything not cut from existing footage
- custom effects or edits: memes, zooms, transitions, specific fonts/colors, green screen
- apply, fill forms, send DMs or join Discord servers for you
- post on a DEDICATED page / fan account for one brand or creator ("post on dedicated X pages") —
  that needs a NEW account the user creates first; also clips of topics far from GTA / streamers
  don't fit the existing channel"""

PROMPT = """Below is a clipping campaign's page and its rules documents. Extract the rules a clipper
must follow as a short checklist. Keep every list item short (max ~12 words). Only include what the
text says — don't invent rules. Include links to the footage to clip in source_videos.

Caption fields are applied to every post EXACTLY, so be precise:
- required_tags: every #hashtag and @mention the rules require, written as given.
- exact_caption: only when the rules give caption text to copy word for word (else null).
- hashtag_policy "only_required" only when the rules forbid other hashtags; max_hashtags only if stated.
- title_tags: only tags/words the rules require in the TITLE.
- disclosure_type "label" for a platform toggle (paid partnership, branded / promotional content),
  "text" for something typed in the caption (#ad, #sponsored, "sponsored by X").
- logo: only when the brand's logo MUST be on the video — its file link (often in the shared files),
  the corner ("bottom right" → bottom_right) and the size if stated (e.g. "15% of the width").
- max_views_per_video: a cap on counted views per clip; countries: only views from these count.

resources: EVERY file, link or reference material the campaign shares or mentions — footage links,
example / reference clips, sounds, logos and overlays, shared folders, Discord / chat invites, forms,
rules pages — each with what it's for. Include ones without a link too (e.g. "4 files unlock after
joining", "use the sound from the brief") with url null.

blockers: every REQUIRED rule that SamClips can't do by itself according to the list below (e.g.
"add the Kick logo watermark" → can't put a logo on the video). Leave out what it can do and
optional suggestions. Empty list if everything required is possible.
A list of platforms you MAY post on ("post on TikTok, Shorts, Reels & X") is NOT a blocker as long as
SamClips can post on at least one of them — only a rule that REQUIRES a platform it can't use is.

{capabilities}

CAMPAIGN PAGE:
{page}

RULES DOCUMENTS:
{docs}
"""


_LABEL_WORDS = ("partnership", "branded", "promotional", "label", "toggle", "paid promotion", "disclosure setting")


def disclosure_kind(disclosure: str) -> str:
    """'label' when the disclosure is a platform toggle ("paid partnership label"), else 'text' (#ad)."""
    text = disclosure.lower()
    if any(w in text for w in _LABEL_WORDS) and "#" not in text:
        return "label"
    return "text"


def hidden_until_join(page_text: str) -> dict:
    """
    {"hidden_rules": n, "hidden_files": n} when the page says rules / files are only visible after
    joining (Content Rewards: "Join to unlock 2 rules and 4 files"; "Content requirements · 2 rules ·
    Visible once you join"). Empty dict when nothing is hidden.
    """
    text = " ".join(page_text.split())
    out: dict = {}
    m = re.search(r"unlock (\d+) rules?(?: and (\d+) files?)?", text, re.I)
    if m:
        out["hidden_rules"] = int(m.group(1))
        if m.group(2):
            out["hidden_files"] = int(m.group(2))
    for key, word in (("hidden_rules", "rules?"), ("hidden_files", "files?")):
        if key not in out:
            m = re.search(rf"(\d+) {word}\s*(?:·|\|)?\s*Visible once you join", text, re.I)
            if m:
                out[key] = int(m.group(1))
    return out


_GDOC = re.compile(r"https://docs\.google\.com/document/d/([\w-]{20,})")
# A doc shared with "Publish to web": …/document/d/e/2PACX-…/pub (no /export there → read the page)
_GDOC_PUB = re.compile(r"https://docs\.google\.com/document/d/e/([\w-]{20,})/pub")


def read_brief(campaign_id: int, notify_user: bool = True) -> dict:
    """Read the campaign's page + rules docs, save the brief, optionally send it to Telegram."""
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None or not c.url:
            raise ValueError(f"Campaign {campaign_id} not found / has no page")
        url, site, title, organizer = c.url, c.site, c.title, c.organizer
        site_platforms = list(c.platforms or [])  # the site's own list — wins over the rules text
        amount = c.pool_usd or c.budget_usd  # helps pick the right Reach page (scout/reach.py)
    page_text = _page_text(url)
    # Reach Clipping campaigns: their own page has the full rules (MVR, audience, hashtags) → add it,
    # and follow the rules docs it links to as well (scout/reach.py)
    from samclips.services.scout import reach

    reach_page = reach.rules_page(title, organizer, page_text, amount)
    reach_text = f"--- Reach campaign page ({reach_page[0]}) ---\n{reach_page[1][:15000]}" if reach_page else ""
    docs = "\n\n".join(x for x in (reach_text, _rules_docs(page_text + "\n" + reach_text)) if x)
    brief = claude.ask_json(
        PROMPT.format(page=page_text[:15000], docs=docs[:25000] or "(none)", capabilities=CAPABILITIES),
        BRIEF_SCHEMA,
        purpose="campaign_brief",
    )
    # What the site hides until you join ("Join to unlock 2 rules and 4 files") → shown in the message,
    # and the brief is read again after joining (join() below)
    brief.update(hidden_until_join(page_text))
    # Shared files / links: which ones SamClips uses, which the user should look at (scout/resources.py)
    from samclips.services.scout import resources

    brief["resources"] = resources.collect(brief, page_links(page_text))
    # The campaign takes none of our platforms (e.g. X only, while its rules doc lists more) → blocker
    from samclips.services.posting.scheduler import OUR_PLATFORMS, platform_names

    takes = platform_names(" ".join(site_platforms))
    if takes and not takes & OUR_PLATFORMS:
        brief.setdefault("blockers", []).insert(0, {
            "rule": f"Only accepts posts on {', '.join(site_platforms)}",
            "why": "SamClips posts to YouTube, Instagram and TikTok only",
            "you_can": "skip this campaign, or post on that platform by hand",
        })  # fmt: skip
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        c.brief, c.brief_at = brief, datetime.now(UTC)
        if brief.get("disclosure") and not brief.get("disclosure_type"):
            brief["disclosure_type"] = disclosure_kind(brief["disclosure"])  # older answers: guess it
        title, joined = c.title, c.joined_at is not None
        # Rules we can't follow lower the fit right away (the next scan scores it the same way)
        if brief.get("blockers") and "can't do" not in (c.score_why or ""):
            c.score = round(c.score * 0.7, 1)
            c.score_why = f"{c.score_why} · {len(brief['blockers'])} rule(s) we can't do ×0.7"
    log.info("Brief read for campaign #%d (%s)", campaign_id, title)
    # New / changed rules → captions of this campaign's clips that aren't posted yet follow them too
    from samclips.services.scout import campaign_clips

    campaign_clips.reapply(campaign_id)
    if notify_user:
        site_name = BY_KEY[site].name if site in BY_KEY else site
        # Next steps right under the rules: make clips from the footage (+ join if not yet)
        from samclips.services.posting.scheduler import usable_campaign

        # Make clips only when we can post it somewhere (an X-only campaign gets Join / Leave only)
        make = {"text": "🎬 Make clips", "callback_data": f"cc:{campaign_id}"}
        buttons = [[make] if usable_campaign(campaign_id) else []]
        if not joined:
            buttons[0].append({"text": "✅ Join", "callback_data": f"cj:{campaign_id}"})
        else:  # joined — hidden rules you don't like? leave right from the rules message
            buttons[0].append({"text": "🚪 Leave", "callback_data": f"cx:{campaign_id}"})
        notify(messages.campaign_brief(campaign_id, title, site_name, brief, joined), buttons=buttons)
    return brief


@job_handler("campaign_clips")
def clips_job(payload: dict) -> None:
    """Make clips for a campaign (queued way: `samclips` CLI / older buttons) — see make_clips()."""
    from samclips.core.jobs import PermanentError

    try:
        make_clips(int(payload["campaign_id"]), videos=int(payload.get("videos", 2)))
    except ValueError as exc:  # can't make clips for it (X only, no footage, rules not read) — retrying won't help
        raise PermanentError(str(exc)) from exc


def make_clips(campaign_id: int, videos: int = 2) -> list[int]:
    """
    🎬 Make clips: find the campaign's newest footage, queue it as videos, and tell Telegram right away —
    which campaign, how many videos, how many are ahead of them in the queue. Raises ValueError (after
    telling Telegram why) when it can't: X only, no footage, rules not read, or already queued.
    """
    from samclips.core.models import Job
    from samclips.services.scout import campaign_clips

    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        title = c.title if c else f"#{campaign_id}"
        # Videos already waiting / being made into clips — the new ones start after them
        ahead = s.scalar(
            select(func.count(Job.id)).where(Job.type == "process_source", Job.status.in_(("queued", "running")))
        ) or 0
    try:
        sids = campaign_clips.start(campaign_id, videos=videos)
    except campaign_clips.AlreadyQueued as exc:
        notify(messages.build("🎬", "Already making clips for it", headline=title[:100], facts=[("💬", str(exc))]))
        raise
    except ValueError as exc:
        notify(messages.build("⚠️", "Can't make clips for this campaign", headline=title[:100],
                              facts=[("💬", str(exc)[:300])]))  # fmt: skip
        raise
    notify(messages.build(
        "🎬", "Making clips for the campaign", headline=title[:100],
        facts=[("📥", f"{len(sids)} video(s) queued"),
               ("⏳", f"{ahead} video(s) ahead in the queue — these start after them" if ahead
                else "Starting now"),
               ("🕐", "Long streams take a while: download → transcript → best moments → render")],
        note="Previews arrive here as the clips are ready.",
    ))  # fmt: skip
    return sids


def make_clips_soon(campaign_id: int) -> None:
    """
    Telegram 🎬 / dashboard Make clips: run make_clips() in a background thread of the API (a few seconds
    of listing the channel), so the "queued" message comes right away — not after the worker finishes
    the video it's busy with (a 12-hour stream can take hours).
    """
    import threading

    def run() -> None:
        try:
            make_clips(campaign_id)
        except ValueError:
            pass  # already told on Telegram
        except Exception as exc:  # noqa: BLE001 - never kill the API; say what went wrong
            log.exception("Make clips for campaign #%d failed", campaign_id)
            notify(messages.build("⚠️", "Make clips failed", facts=[("💬", str(exc).splitlines()[0][:300])]))

    threading.Thread(target=run, name=f"make-clips-{campaign_id}", daemon=True).start()


def join(campaign_id: int) -> bool:
    """Click "Join Campaign" on the site (user asked for it), then refresh the brief."""
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None or not c.url:
            raise ValueError(f"Campaign {campaign_id} not found")
        url, title = c.url, c.title
    with open_browser("hub") as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        pause(4, 6)
        button = page.get_by_role("button", name=re.compile(r"^\s*join( campaign)?\s*$", re.I)).first
        if not button.count():
            # Already joined (no Join button) or a different page layout
            log.info("Campaign #%d: no Join button (already joined?)", campaign_id)
        else:
            human_click(button)
            pause(3, 5)
    with session_scope() as s:
        s.get(Campaign, campaign_id).joined_at = datetime.now(UTC)
    notify(messages.build("✅", "Joined campaign", headline=title, note="Reading its full rules now…"))
    read_brief(campaign_id)
    return True


def leave(campaign_id: int) -> dict:
    """
    🚪 Leave a campaign (user asked: Telegram "Yes, leave" / dashboard): leave it on the site, then
    forget it in SamClips — hidden for good, nothing more made or posted for it. Posts already live
    stay up (deleting them is a separate, explicit step). Returns what was cleaned up.
    """
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None:
            raise ValueError(f"Campaign {campaign_id} not found")
        url, title, site = c.url, c.title, c.site
    # --- 1. On the site (only Content Rewards has a Leave button we know) ---
    site_note = None
    if site == "contentrewards" and url:
        try:
            _leave_on_site(url)
        except Exception as exc:  # noqa: BLE001 - still forget it here; the user can leave by hand
            log.warning("Campaign #%d: leaving on the site failed: %s", campaign_id, exc)
            site_note = f"Couldn't leave on the site ({str(exc).splitlines()[0][:120]}) — leave it by hand"
    elif url:
        site_note = "Leave it on the site by hand (only Content Rewards is automated)"
    # --- 2. In SamClips ---
    done = _forget(campaign_id)
    notify(messages.build(
        "🚪", "Left campaign", headline=title,
        facts=[("🗓", f"{done['posts']} scheduled post(s) cancelled" if done["posts"] else None),
               ("🎬", f"{done['videos']} video(s) stopped" if done["videos"] else None),
               ("✂️", f"{done['clips']} unposted clip(s) skipped" if done["clips"] else None),
               ("⚠️", site_note)],
        link=("Open campaign", url) if site_note and url else None,
        note="It won't show in Campaigns, Discover or alerts again. Posts already live stay up.",
    ))  # fmt: skip
    return done


# The campaign page's ⋮ menu → "Leave campaign" → a confirm step (its wording is matched loosely)
_LEAVE_ITEM = re.compile(r"leave campaign", re.I)
_LEAVE_CONFIRM = re.compile(r"^\s*(leave( campaign)?|yes,? leave|confirm)\s*$", re.I)


def _leave_on_site(url: str) -> None:
    """Content Rewards: ⋮ next to "Submit clip" → Leave campaign → confirm; checks the Join button is back."""
    from samclips.services.posting.instagram import PostError, _screenshot

    with open_browser("hub") as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        pause(4, 6)
        page.keyboard.press("Escape")  # the site's chat panel can sit open and block every click
        pause(0.8, 1.2)
        submit = page.locator("button:has-text('Submit clip'):visible").first
        if not submit.count():
            log.info("No 'Submit clip' button — not joined on the site (already left?)")
            return
        # The ⋮ button: labelled "More actions for <campaign>"; else the button right of "Submit clip"
        kebab = page.locator("button[aria-label^='More actions']:visible").first
        if not kebab.count():
            box = submit.bounding_box()
            kebab = None
            for b in page.locator("button:visible").all():
                bb = b.bounding_box()
                right_edge = box["x"] + box["width"]
                if bb and abs(bb["y"] - box["y"]) < 20 and right_edge - 5 < bb["x"] < right_edge + 80:
                    kebab = b
        if kebab is None:
            raise PostError(f"no ⋮ menu next to Submit clip — screenshot: {_screenshot(page, 'leave_no_menu')}")
        # Open the menu; a click before the page has finished loading does nothing → up to 3 tries
        item = page.get_by_role("menuitem", name=_LEAVE_ITEM).first
        for _ in range(3):
            _click_at(page, kebab)
            try:
                item.wait_for(state="visible", timeout=3_000)
                break
            except Exception:  # noqa: BLE001 - Playwright TimeoutError: menu didn't open yet
                page.keyboard.press("Escape")
                pause(1.5, 2.5)
        if not item.is_visible():
            raise PostError(f"no 'Leave campaign' in the menu — screenshot: {_screenshot(page, 'leave_no_item')}")
        _click_at(page, item)
        pause(1.5, 2.5)
        _screenshot(page, "leave_confirm")  # what the site asked (kept for checking)
        # A confirm step ("Leave campaign?" → Leave), when the site asks
        dialog = page.locator("[role=dialog]:visible, [role=alertdialog]:visible")
        confirm = dialog.get_by_role("button", name=_LEAVE_CONFIRM)
        if confirm.count():
            _click_at(page, confirm.last)
            pause(3, 4)
        # Proof: the Join button is back / Submit clip is gone
        page.reload(wait_until="domcontentloaded")
        pause(4, 5)
        if page.locator("button:has-text('Submit clip'):visible").count():
            raise PostError(f"still joined after Leave — screenshot: {_screenshot(page, 'leave_still_joined')}")


def _click_at(page, loc) -> None:  # noqa: ANN001 - Playwright Page / Locator
    """
    Click the middle of an element with the mouse, like a person. Content Rewards keeps its chat panel
    open as a hidden dialog, which marks the page "inert" — Playwright's normal click then waits forever.
    """
    box = loc.bounding_box()
    if box is None:
        raise RuntimeError("element has no position on the page")
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y, steps=8)
    pause(0.2, 0.5)
    page.mouse.click(x, y)


def _forget(campaign_id: int) -> dict:
    """Left → hidden for good, scheduled posts cancelled, queued videos stopped, unposted clips skipped."""
    from samclips.core.models import Clip, Job, LiveChannel, Moment, Post, Source
    from samclips.services.pipeline import load_options

    done = {"posts": 0, "videos": 0, "clips": 0}
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        c.joined_at, c.left_at, c.alerted = None, datetime.now(UTC), True
        # Scheduled posts for it → cancelled (posts already live stay)
        for post in s.scalars(select(Post).where(Post.campaign_id == campaign_id, Post.status == "scheduled")).all():
            post.status, post.error = "cancelled", "campaign left"
            done["posts"] += 1
        # Live recordings set up for it → no campaign any more
        for ch in s.scalars(select(LiveChannel).where(LiveChannel.campaign_id == campaign_id)).all():
            ch.campaign_id = None
        # Its videos: queued ones stop; their clips that aren't posted are skipped
        for src in s.scalars(select(Source)).all():
            if int(load_options(src.id).get("campaign_id") or 0) != campaign_id:
                continue
            if src.status == "queued":
                src.status, src.error = "skipped", "campaign left"
                for job in s.scalars(select(Job).where(Job.type == "process_source", Job.status == "queued")).all():
                    if int((job.payload or {}).get("source_id") or 0) == src.id:
                        job.status, job.error = "failed", "campaign left"
                done["videos"] += 1
            for clip in s.scalars(
                select(Clip).join(Moment, Moment.id == Clip.moment_id).where(
                    Moment.source_id == src.id, Clip.status.in_(("pending_review", "approved"))
                )
            ).all():
                live = s.scalar(select(Post.id).where(Post.clip_id == clip.id, Post.status.in_(("posted", "posting"))))
                if not live:
                    clip.status, clip.error = "skipped", "campaign left"
                    done["clips"] += 1
    log.info("Campaign #%d left: %s", campaign_id, done)
    return done


# ---------------------------------------------------------------- helpers


def _page_text(url: str) -> str:
    """The campaign page's visible text with collapsed descriptions expanded."""
    with open_browser("hub") as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        pause(4, 6)
        more = page.get_by_role("button", name=re.compile(r"show more|read more", re.I))
        for i in range(min(more.count(), 3)):
            try:
                human_click(more.nth(i))
                pause(0.8, 1.5)
            except Exception:  # hidden / already expanded
                pass
        # Links are part of the rules: footage, rules docs, Drive folders, example clips, Discord …
        # ([label, href] of every link; the site's own navigation is dropped below)
        links = page.evaluate(
            "() => [...document.querySelectorAll('a[href]')].map(a => [(a.innerText || '').trim(), a.href])"
        )
        text = page.inner_text("body")
    host = urlparse(url).netloc
    keep: dict[str, str] = {}
    for label, href in links:
        if not href.startswith("http") or urlparse(href).netloc == host or href in keep:
            continue  # the site's own pages (menus, "All campaigns", profile)
        keep[href] = " ".join(label.split())[:80]
    # "label — url" per line (page_links() reads them back; the rules docs are found by their URL)
    extra = "\n".join(f"{label} — {href}" if label else href for href, label in keep.items())
    return f"{text}\n\nLINKS ON THE PAGE:\n{extra}"


def page_links(page_text: str) -> list[tuple[str, str]]:
    """The (label, url) pairs listed under "LINKS ON THE PAGE:" by _page_text()."""
    block = page_text.split("LINKS ON THE PAGE:", 1)[1] if "LINKS ON THE PAGE:" in page_text else ""
    out = []
    for line in block.splitlines():
        label, _, url = line.rpartition(" — ")
        url = url.strip()
        if url.startswith("http"):
            out.append((label.strip(), url))
    return out


def _rules_docs(page_text: str) -> str:
    """Plain text of public Google Docs linked from the page (fetched directly, no browser)."""
    from samclips.services.scout.reach import html_text

    out = []
    # "Published to the web" docs (Kai Cenat's rules, 2026-11): the /pub page IS the document
    for pub_id in dict.fromkeys(_GDOC_PUB.findall(page_text)):
        try:
            resp = httpx.get(f"https://docs.google.com/document/d/e/{pub_id}/pub", timeout=30, follow_redirects=True)
            if resp.status_code == 200:
                out.append(f"--- doc {pub_id[:12]}… (published) ---\n{html_text(resp.text)}")
            else:
                log.info("Published rules doc %s… not readable (%s)", pub_id[:12], resp.status_code)
        except httpx.HTTPError as exc:
            log.warning("Published rules doc %s… failed: %s", pub_id[:12], exc)
    for doc_id in dict.fromkeys(_GDOC.findall(page_text)):  # unique, in order
        if doc_id == "e":
            continue  # the "/d/e/…" form above
        try:
            resp = httpx.get(
                f"https://docs.google.com/document/d/{doc_id}/export?format=txt", timeout=30, follow_redirects=True
            )
            if resp.status_code == 200 and "text/plain" in resp.headers.get("content-type", ""):
                out.append(f"--- doc {doc_id} ---\n{resp.text.strip()}")
            else:
                log.info("Rules doc %s not public (%s)", doc_id, resp.status_code)
        except httpx.HTTPError as exc:
            log.warning("Rules doc %s failed: %s", doc_id, exc)
    return "\n\n".join(out)


# ---------------------------------------------------------------- worker jobs


@job_handler("campaign_brief")
def brief_job(payload: dict) -> None:
    """Read a campaign's rules (Telegram 'Read rules' button / dashboard)."""
    read_brief(int(payload["campaign_id"]))


@job_handler("campaign_leave")
def leave_job(payload: dict) -> None:
    """Leave a campaign (Telegram "Yes, leave" / dashboard Leave)."""
    leave(int(payload["campaign_id"]))


@job_handler("campaign_join")
def join_job(payload: dict) -> None:
    """Join a campaign on its site (Telegram 'Join' button / dashboard)."""
    join(int(payload["campaign_id"]))
