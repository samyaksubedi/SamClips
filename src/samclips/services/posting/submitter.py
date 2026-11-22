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
    """Content Rewards: "Clip limit reached" — too many of our clips are waiting for the brand's approval."""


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
    try:
        if not info["joined"]:
            raise PostError("the campaign isn't joined yet (tap Join on its alert first)")
        if info["site"] != "contentrewards":
            site_name = BY_KEY[info["site"]].name if info["site"] in BY_KEY else info["site"]
            raise PostError(f"auto-submit for {site_name} isn't built yet")
        _contentrewards_waiting(info["campaign_url"], info["link"])
    except SubmitLimit as exc:
        _limit_reached(sub_campaign_id(submission_id), info["title"], str(exc))
        _done(submission_id, "limit", f"clip limit reached: {exc}"[:500])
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
    "link_box": ["[role='dialog'] input[type='url']", "[role='dialog'] input[placeholder*='http' i]"],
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
        body = page.inner_text("body")
        if "clip limit reached" in body.lower():
            lines = body.splitlines()
            why = next((ln for ln in lines if "limit for clips" in ln.lower()), "Clip limit reached")
            raise SubmitLimit(why.strip())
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
            _click_at(page, box)  # (the site's hidden chat panel makes normal clicks wait forever)
            page.keyboard.type(link, delay=35)
            pause(1, 2)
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


def dry_run(campaign_id: int) -> None:
    """Open a joined campaign's Submit form, tick the box, Cancel — proves the automation works."""
    with session_scope() as s:
        camp = s.get(Campaign, campaign_id)
        if camp is None or camp.site != "contentrewards":
            raise ValueError(f"Campaign {campaign_id} isn't a Content Rewards campaign")
        url = camp.url
    _contentrewards(url, None, dry_run=True)


def _contentrewards_waiting(campaign_url: str, link: str) -> None:
    """_contentrewards(), but a busy hub browser / low RAM waits (up to ~3 min) instead of 'by hand'."""
    from samclips.services.browser.session import BrowserBusy, NoRAM

    for attempt in range(12):
        try:
            _contentrewards(campaign_url, link)
            return
        except (BrowserBusy, NoRAM):
            if attempt == 11:
                raise
            time.sleep(15)


def sub_campaign_id(submission_id: int) -> int:
    with session_scope() as s:
        return s.get(Submission, submission_id).campaign_id


def _limit_reached(campaign_id: int, title: str, why: str) -> None:
    """Hold the campaign's posts and tell Telegram (once — until it's cleared again)."""
    with session_scope() as s:
        c = s.get(Campaign, campaign_id)
        first = c.submit_limit_at is None
        c.submit_limit_at = c.submit_limit_at or datetime.now(UTC)
        c.submit_limit_checked_at = datetime.now(UTC)
        held = s.query(Post).filter(Post.campaign_id == campaign_id, Post.status == "scheduled").count()
    if first:
        notify(messages.build(
            "⏸", "Clip limit reached — posts on hold", headline=title[:100],
            facts=[("💬", why[:250]), ("🗓", f"{held} scheduled post(s) of this campaign wait"),
                   ("🔁", "Checked every hour — posting resumes by itself when you can submit again")],
            note="Held, not lost: a post only counts if it's submitted within 30 min of going live.",
        ))  # fmt: skip


def schedule_limit_checks() -> int:
    """(worker, every minute) campaigns on hold whose last check is ≥ 1 h old → a check job (hub browser)."""
    from datetime import timedelta

    from sqlalchemy import select

    due = datetime.now(UTC) - timedelta(hours=1)
    queued = 0
    with session_scope() as s:
        for c in s.scalars(select(Campaign).where(Campaign.submit_limit_at.is_not(None))).all():
            checked = c.submit_limit_checked_at
            if checked and checked.replace(tzinfo=UTC) > due:
                continue
            waiting = s.scalar(select(Job.id).where(
                Job.type == "check_submit_limit", Job.status.in_(("queued", "running")),
            ).limit(1))  # fmt: skip
            if waiting:
                continue
            c.submit_limit_checked_at = datetime.now(UTC)  # don't queue it again every minute
            s.add(Job(type="check_submit_limit", payload={"campaign_id": c.id}, priority=12, max_attempts=1))
            queued += 1
    return queued


@job_handler("check_submit_limit")
def check_limit_job(payload: dict) -> None:
    """Is the campaign's "Clip limit reached" gone? → clear the hold, re-space its posts, tell Telegram."""
    from samclips.services.posting import scheduler

    cid = int(payload["campaign_id"])
    with session_scope() as s:
        c = s.get(Campaign, cid)
        if c is None or c.submit_limit_at is None:
            return
        url, title = c.url, c.title
    with open_browser("hub") as ctx:
        page = ctx.pages[0]
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        pause(5, 7)
        still = "clip limit reached" in page.inner_text("body").lower()
    if still:
        log.info("Campaign #%d: clip limit still reached — posts stay on hold", cid)
        return
    with session_scope() as s:
        c = s.get(Campaign, cid)
        c.submit_limit_at, c.submit_limit_checked_at = None, None
    scheduler.reschedule_all()  # the held (overdue) posts get proper 10–15 min slots again
    note = "The brand approved enough clips: its posts go out again at the usual pace."
    notify(messages.build("▶️", "Clip limit cleared — posting resumes", headline=title[:100], note=note))


def _done(submission_id: int, status: str, error: str | None) -> None:
    with session_scope() as s:
        sub = s.get(Submission, submission_id)
        sub.status, sub.error = status, error
        if status == "submitted":
            sub.submitted_at = datetime.now(UTC)
