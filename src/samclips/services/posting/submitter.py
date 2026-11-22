"""
posting/submitter.py — submit a posted clip's link to its campaign (PLAN Phase 6g).

Clipping sites only pay for views on posts you SUBMIT — Content Rewards wants the link within
30 minutes of posting, Vyro counts views only from submission. So right after the publisher posts
a clip that was made for a campaign:

    queue(post_id)        → `submit_post` job (high priority)
    submit(post_id)       hub bot browser: campaign page → Submit → paste link → confirm

If the site can't be automated (not joined, account not connected, page changed), the user gets a
Telegram message with the post link + campaign link to submit by hand inside the time limit.

Content Rewards' Submit form was inspected on joined campaigns (2026-11-22; two layouts) and the
whole flow passes `dry_run(campaign_id)` (fills the form, ticks the box, cancels — nothing sent).
The first REAL submit is the final proof: the dialog closing = accepted.
"""

import logging
import re
import time
from datetime import UTC, datetime

from samclips.core.db import session_scope
from samclips.core.jobs import job_handler
from samclips.core.models import Campaign, Job, Post, Submission
from samclips.services.browser.session import open_browser, pause
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify
from samclips.services.posting.instagram import PostError, _screenshot
from samclips.services.scout.brief import _click_at  # mouse click by position (inert page)
from samclips.services.scout.sites import BY_KEY

log = logging.getLogger(__name__)

DEADLINE_MIN = 30  # Content Rewards: submit within 30 minutes of posting


def queue(post_id: int) -> int | None:
    """After a post goes live: queue its submission if it was made for a campaign."""
    with session_scope() as s:
        post = s.get(Post, post_id)
        if post is None or not post.campaign_id or not post.post_url:
            return None
        sub = Submission(post_id=post_id, campaign_id=post.campaign_id)
        s.add(sub)
        s.flush()
        sub_id = sub.id
        s.add(Job(type="submit_post", payload={"submission_id": sub_id}, priority=25, max_attempts=2))
    return sub_id


def _minutes_late(posted_at, deadline_min: int) -> int:  # noqa: ANN001 - datetime | None
    """Minutes past the campaign's submit deadline (0 = still in time / unknown)."""
    if posted_at is None:
        return 0
    from datetime import UTC, datetime, timedelta

    posted = posted_at.replace(tzinfo=UTC) if posted_at.tzinfo is None else posted_at
    over = datetime.now(UTC) - (posted + timedelta(minutes=deadline_min))
    return max(0, int(over.total_seconds() // 60))


@job_handler("submit_post")
def submit_job(payload: dict) -> None:
    submit(int(payload["submission_id"]))


class SubmitLimit(PostError):
    """The campaign takes no submission from us right now (clip limit, creator max, paused, closed)."""


def intake_status(html: str) -> dict:
    """
    Content Rewards' own 'campaign-intake status' from a campaign page (2026-11-22):
      clipLimitReached   too many of our clips wait for the brand's approval (scope: campaign) —
                         frees up as they approve, or at clipLimitOpensAt (30 days after the oldest)
      creatorMaxReached  we hit the campaign's maximum for one creator
      held / intake      the campaign is paused / not taking clips ("open" = it is)
    The limit's NUMBER isn't published (Dylan Page: reached after 3 submissions) — only these flags.
    """
    m = re.search(r'\{"almostFull":[^{}]*?"campaignId":"[^"]+"[^{}]*\}', html.replace('\\"', '"'))
    if not m:
        return {}
    import json

    try:
        return json.loads(m.group(0))
    except ValueError:
        return {}


def blocked_reason(status: dict) -> str | None:
    """Why we can't submit right now (None = we can)."""
    if status.get("clipLimitReached"):
        opens = (status.get("clipLimitOpensAt") or "")[:10]
        return ("clip limit reached — too many clips waiting for the brand's approval"
                + (f"; opens again {opens} or sooner as they approve" if opens else ""))  # fmt: skip
    if status.get("creatorMaxReached"):
        return "the campaign's maximum for one creator is reached"
    if status.get("held"):
        return "the campaign is on hold"
    if status.get("intake") not in (None, "open"):
        return f"the campaign isn't taking clips ({status.get('intake')})"
    return None


def submit(submission_id: int) -> bool:
    """Submit one post link to its campaign. Falls back to a 'submit by hand' Telegram message."""
    with session_scope() as s:
        sub = s.get(Submission, submission_id)
        post = s.get(Post, sub.post_id)
        camp = s.get(Campaign, sub.campaign_id)
        info = {"link": post.post_url, "platform": post.platform, "campaign_url": camp.url,
                "title": camp.title, "site": camp.site, "joined": camp.joined_at is not None,
                # The campaign's own "submit within N min" rule (else the usual 30 min)
                "deadline": int((camp.brief or {}).get("submit_within_min") or DEADLINE_MIN),
                "posted_at": post.posted_at}  # fmt: skip
    late = _minutes_late(info["posted_at"], info["deadline"])
    if late:
        # Past the window already (e.g. its link was found too late): the site would refuse it, and a
        # "submit by hand" message can't help either — record it, quietly
        _done(submission_id, "missed", f"{info['deadline']}-min submit window passed {late} min ago")
        return False
    try:
        if not info["joined"]:
            raise PostError("the campaign isn't joined yet (tap Join on its alert first)")
        if info["site"] != "contentrewards":
            site_name = BY_KEY[info["site"]].name if info["site"] in BY_KEY else info["site"]
            raise PostError(f"auto-submit for {site_name} isn't built yet")
        _contentrewards_waiting(info["campaign_url"], info["link"], _deadline(info["posted_at"], info["deadline"]))
    except SubmitLimit as exc:
        # Not a failure: the post stays up on the socials (views still grow the channel), it just
        # isn't in the campaign. One Telegram note when the limit starts — none per post.
        _limit_reached(sub_campaign_id(submission_id), info["title"], str(exc))
        _done(submission_id, "not_submitted", str(exc)[:500])
        return False
    except Exception as exc:
        reason = str(exc).splitlines()[0][:300]
        delivered = notify(
            messages.build(
                "📨", "Submit this post by hand",
                headline=info["title"][:100],
                facts=[("🔗", info["link"]),
                       ("⏰", f"⚠️ deadline passed {late} min ago ({info['deadline']} min after posting)" if late
                        else f"within {info['deadline']} min of posting"),
                       ("💬", reason)],
                link=("Open campaign", info["campaign_url"] or ""),
            )
        )  # fmt: skip
        if not delivered:
            raise RuntimeError(
                f"Submission #{submission_id} needs manual action, but Telegram delivery failed"
            ) from exc
        _done(submission_id, "manual", reason)
        log.warning("Submission #%d needs a manual submit: %s", submission_id, reason)
        return False
    _done(submission_id, "submitted", None)
    _limit_cleared(sub_campaign_id(submission_id), info["title"])
    notify(messages.build("📨", "Submitted to the campaign", headline=info["title"][:100],
                          facts=[("🔗", info["link"]), ("⏳", "waiting for the campaign's review")]))  # fmt: skip
    return True


# Content Rewards' Submit form — inspected on a joined campaign (2026-11-22):
#   campaign page: orange "Submit clip" button (a hidden mobile copy exists too → :visible)
#   dialog "Submit clip link": url input · 3 live checks (linked account / not submitted before /
#   posted < 30 min) · REQUIRED "I've read the requirements…" checkbox · Cancel · "Submit clip"
#   (disabled until the link passes the checks and the box is ticked)
# Missing elements are repaired by browser/healing.py (Claude + screenshot) and confirmed on success.
SELECTORS = {
    "submit": ["button:has-text('Submit clip'):visible", "[role='button']:has-text('Submit clip'):visible"],
    # VISIBLE boxes only: the site's chat panel is a [role=dialog] too (typing went into nothing)
    "link_box": [
        "[role='dialog'] input[placeholder*='link' i]:visible",
        "[role='dialog'] input[type='url']:visible",
        "[role='dialog'] input[placeholder*='http' i]:visible",
    ],
    # The real checkbox is covered by a styled box → click its label (like a person does)
    "agree": [
        "[role='dialog'] label:has(input[type='checkbox'])",
        "[role='dialog'] label:has-text('read the requirements')",
    ],
    "confirm": ["[role='dialog'] button:has-text('Submit clip')", "[role='dialog'] button:has-text('Submit')"],
    "cancel": ["[role='dialog'] button:has-text('Cancel')"],
}
SCRIPT = "contentrewards_submit"
ENABLE_WAIT_SEC = 25  # the 3 link checks run on the site after pasting — give them time
# Content Rewards' success screen: "Clip submitted · Your clip is submitted and now part of the campaign"
_ACCEPTED = re.compile(r"clip submitted|now part of the campaign|submitted successfully")
_DONE = re.compile(r"^\s*done\s*$", re.I)


def _need(page, key: str, wait_ms: int, what: str):  # noqa: ANN001, ANN202
    """Element `key` (saved repairs first); missing → repaired by Claude; else stop with a screenshot."""
    from samclips.services.browser import healing

    loc = healing.find(page, SCRIPT, key, SELECTORS[key], wait_ms)
    if loc is None:
        loc = healing.repair(page, SCRIPT, key, what, SELECTORS[key], live=False)
    if loc is None:
        shot = _screenshot(page, f"submit_no_{key}")
        raise PostError(f"no {what} on the campaign page — screenshot: {shot}")
    return loc


def _contentrewards(campaign_url: str, link: str | None, *, dry_run: bool = False) -> None:
    """
    Content Rewards: campaign page → "Submit clip" → paste the post link → tick "I've read the
    requirements" → wait until the site's link checks pass (button enabled) → "Submit clip" →
    the dialog closes = accepted. Still open → the site refused it (its text goes in the error).

    dry_run: open the form, tick the box, then Cancel — checks every step except sending.
    """
    from samclips.services.browser import healing

    with open_browser("hub") as ctx:
        page = ctx.pages[0]
        page.goto(campaign_url, wait_until="domcontentloaded", timeout=60_000)
        pause(4, 6)
        why = blocked_reason(intake_status(page.content()))
        if why is None and "clip limit reached" in page.inner_text("body").lower():
            why = "clip limit reached — too many clips waiting for the brand's approval"  # wording fallback
        if why:
            raise SubmitLimit(why)
        # Open the form; a click while the page is still loading does nothing → up to 3 tries
        submit = _need(page, "submit", 10_000, "Submit clip button")
        for _ in range(3):
            _click_at(page, submit)
            try:
                page.locator(SELECTORS["link_box"][0]).first.wait_for(state="visible", timeout=4_000)
                break
            except Exception:  # noqa: BLE001 - Playwright TimeoutError: the form didn't open yet
                pause(1.5, 2.5)
        box = _need(page, "link_box", 10_000, "link box in the Submit form")
        if link:
            _type_link(page, box, link)
        agree = _need(page, "agree", 10_000, "'I've read the requirements' checkbox")
        tick = page.locator("[role='dialog'] input[type='checkbox']").first
        if not (tick.count() and tick.is_checked()):
            _click_at(page, agree)
        pause(0.5, 1)
        if tick.count() and not tick.is_checked():
            shot = _screenshot(page, "submit_not_ticked")
            raise PostError(f"couldn't tick 'I've read the requirements' — screenshot: {shot}")
        confirm = _need(page, "confirm", 10_000, "Submit clip button of the form")
        dialog = page.locator("[role='dialog']").last
        if dry_run:
            # Everything found → close the form without sending anything
            shot = _screenshot(page, "submit_dry_run")
            # Two form layouts exist: one with Cancel, one without (closed by Escape)
            cancel = page.locator(SELECTORS["cancel"][0]).first
            if cancel.count() and cancel.is_visible():
                _click_at(page, cancel)
            else:
                page.keyboard.press("Escape")
            healing.confirm(SCRIPT)
            log.info("Submit dry run passed — form filled up to the last click (screenshot: %s)", shot)
            return
        # --- Wait for the site's 3 checks on the link (linked account / new / < 30 min) ---
        for _ in range(ENABLE_WAIT_SEC * 2):
            if confirm.is_enabled():
                break
            page.wait_for_timeout(500)
        else:
            shot = _screenshot(page, "submit_checks_failed")
            healing.discard_trials(SCRIPT)
            detail = " ".join(dialog.inner_text().split())[:300] if dialog.count() else ""
            raise PostError(f"the site's link checks didn't pass ({detail}) — screenshot: {shot}")
        _click_at(page, confirm)
        # --- Accepted = a "Clip submitted · … now part of the campaign · Done" screen, or the dialog
        # closing; anything else after 15 s = the site said no (its text goes in the error) ---
        for _ in range(30):
            text = " ".join(page.locator("[role=dialog]:visible").all_inner_texts()).lower()
            if _ACCEPTED.search(text):
                done = page.locator("[role=dialog]:visible").get_by_role("button", name=_DONE)
                if done.count():
                    _click_at(page, done.last)  # close the success screen like a person would
                break
            if not page.locator("[role=dialog]:visible").count():
                break  # the dialog simply closed = accepted
            page.wait_for_timeout(500)
        else:
            shot = _screenshot(page, "submit_error")
            healing.discard_trials(SCRIPT)
            detail = " ".join(dialog.inner_text().split())[:300] if dialog.count() else ""
            raise PostError(f"the site didn't accept the submission ({detail}) — screenshot: {shot}")
        healing.confirm(SCRIPT)  # the whole form worked → repairs made on the way are proven


def _type_link(page, box, link: str) -> None:  # noqa: ANN001 - Playwright Page / Locator
    """
    Type the post link and make sure it LANDED in the box. When a platform "isn't loading right now"
    (seen for YouTube, 2026-11-22: "@clippedinvix · YouTube isn't loading right now. Paste its link"),
    the site wants it pasted via "N posts can't be submitted" → the account's "Paste link" button.
    """
    _click_at(page, box)  # (the site's hidden chat panel makes normal clicks wait forever)
    page.keyboard.type(link, delay=35)
    pause(1, 2)
    if _landed(box, link):
        return
    log.info("Link didn't land in the box — using the account's 'Paste link' route")
    cant = page.get_by_text("can't be submitted").last
    if cant.count():
        _click_at(page, cant)
        pause(1.5, 2.5)
        paste = page.get_by_role("button", name="Paste link").first
        if paste.count():
            _click_at(page, paste)
            pause(1.5, 2.5)
    box = page.locator(SELECTORS["link_box"][0]).first
    if not box.count():
        box = page.locator("[role='dialog'] input:visible").first
    _click_at(page, box)
    page.keyboard.press("Control+A")
    page.keyboard.type(link, delay=35)
    pause(1, 2)
    if not _landed(box, link):
        raise PostError(f"the link didn't go into the Submit form — screenshot: {_screenshot(page, 'submit_no_link')}")


def _landed(box, link: str) -> bool:  # noqa: ANN001 - Playwright Locator
    """Is `link` in the box (its id part at least — the site may tidy the URL)?"""
    try:
        value = box.input_value()
    except Exception:  # noqa: BLE001 - box went away
        return False
    return bool(value) and link.rstrip("/").split("/")[-1] in value


def dry_run(campaign_id: int) -> None:
    """Open a joined campaign's Submit form, tick the box, Cancel — proves the automation works."""
    with session_scope() as s:
        camp = s.get(Campaign, campaign_id)
        if camp is None or camp.site != "contentrewards":
            raise ValueError(f"Campaign {campaign_id} isn't a Content Rewards campaign")
        url = camp.url
    _contentrewards(url, None, dry_run=True)


def _deadline(posted_at, minutes: int) -> float:  # noqa: ANN001 - datetime | None
    """Unix time by which the submit must be done (1 min of slack before the site's limit)."""
    if posted_at is None:
        return time.time() + 10 * 60
    posted = posted_at.replace(tzinfo=UTC) if posted_at.tzinfo is None else posted_at
    return posted.timestamp() + (minutes - 1) * 60


def _contentrewards_waiting(campaign_url: str, link: str, until: float) -> None:
    """_contentrewards(), but a busy hub browser / low RAM waits — right up to the deadline."""
    from samclips.services.browser.session import BrowserBusy, NoRAM

    while True:
        try:
            _contentrewards(campaign_url, link)
            return
        except (BrowserBusy, NoRAM):
            if time.time() + 60 > until:
                raise
            time.sleep(15)


def sub_campaign_id(submission_id: int) -> int:
    with session_scope() as s:
        return s.get(Submission, submission_id).campaign_id


def _limit_reached(campaign_id: int, title: str, why: str) -> None:
    """Remember the campaign is full and tell Telegram once (until a submit works again)."""
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        first = c.submit_limit_at is None
        c.submit_limit_at = c.submit_limit_at or datetime.now(UTC)
        c.submit_limit_checked_at = datetime.now(UTC)
        held = s.query(Post).filter(Post.campaign_id == campaign_id, Post.status == "scheduled").count()
    if first:
        notify(messages.build(
            "⏸", "Campaign full for now — posting on socials only", headline=title[:100],
            facts=[("💬", why[:250]),
                   ("🗓", f"{held} scheduled post(s) still go out — they just aren't submitted"),
                   ("🔁", "Each new post checks again; submitting resumes by itself")],
        ))  # fmt: skip


def _limit_cleared(campaign_id: int, title: str) -> None:
    """A submit worked again after the limit → note it once and forget the limit."""
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        if c is None or c.submit_limit_at is None:
            return
        c.submit_limit_at, c.submit_limit_checked_at = None, None
    notify(messages.build("▶️", "Submitting again", headline=title[:100],
                          note="The campaign takes our clips again — new posts are submitted as usual."))  # fmt: skip


def _done(submission_id: int, status: str, error: str | None) -> None:
    with session_scope() as s:
        sub = s.get(Submission, submission_id)
        sub.status, sub.error = status, error
        if status == "submitted":
            sub.submitted_at = datetime.now(UTC)
