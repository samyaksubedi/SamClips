"""
posting/deleter.py — take a NON-campaign clip down from every platform it was posted on (user request
2026-11-22: auto-approved clips of creators without a campaign can be removed with one tap).

    delete_clip_everywhere(clip_id)   job: refuses campaign clips (they were submitted for payout);
                                      cancels the clip's not-yet-posted posts; deletes each live post
                                      (Instagram, TikTok, YouTube) in the channel's bot browser;
                                      Telegram summary with what was deleted / what to do by hand

Per platform (the clicks a person makes; steps checked 2026-11-22 on @clippedinvix where noted):
    Instagram  the post's page → ⋯ More options → Delete → Delete            (checked)
    TikTok     TikTok Studio → Posts → the row with the video's link → ⋯ → Delete → Delete
               (TikTok keeps it 30 days under "Recently deleted", not public) (checked)
    YouTube    YouTube Studio → Content → the row with the video's id → Options → Delete forever →
               tick "I understand" → Delete forever                           (first real use = test)
Anything that fails → the post stays "posted", Telegram says which link to delete by hand.
"""

import logging
import re
import time
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.jobs import job_handler
from samclips.core.models import Account, Channel, Post
from samclips.services.browser.session import open_browser, pause

log = logging.getLogger(__name__)


class NotAllowed(RuntimeError):
    """A campaign clip — never deleted from here."""


def campaign_linked(clip_id: int) -> bool:
    """True when any post of the clip was made for a campaign (those are never deleted here)."""
    with session_scope() as s:
        return bool(s.scalar(select(Post.id).where(Post.clip_id == clip_id, Post.campaign_id.is_not(None)).limit(1)))


def delete_clip_everywhere(clip_id: int) -> dict:
    """Delete every live post of a non-campaign clip; returns {"deleted": [...], "failed": [...], "cancelled": n}."""
    from samclips.services.posting import scheduler

    if campaign_linked(clip_id):
        raise NotAllowed(f"clip #{clip_id} was posted for a campaign — not deleting it")
    cancelled = scheduler.cancel_clip_posts(clip_id)
    with session_scope() as s:
        rows = s.execute(
            select(Post.id, Post.platform, Post.post_url, Channel.slug)
            .join(Account, Account.id == Post.account_id)
            .join(Channel, Channel.id == Account.channel_id)
            .where(Post.clip_id == clip_id, Post.status == "posted", Post.post_url.is_not(None))
        ).all()
    report: dict = {"deleted": [], "failed": [], "cancelled": cancelled}
    for post_id, platform, url, channel in rows:
        try:
            ok = {"instagram": _instagram, "tiktok": _tiktok, "youtube": _youtube}[platform](channel, url)
        except Exception as exc:
            log.warning("Deleting post #%d (%s) failed", post_id, platform, exc_info=True)
            ok, url = False, f"{url} ({str(exc).splitlines()[0][:120]})"
        if ok:
            with session_scope() as s:
                s.get(Post, post_id).status = "deleted"
            report["deleted"].append(platform)
        else:
            report["failed"].append(f"{platform}: {url}")
    return report


@job_handler("delete_clip_everywhere")
def delete_job(payload: dict) -> None:
    """Background job (Telegram 🗑 Delete everywhere → confirm)."""
    from samclips.services.notify import messages
    from samclips.services.notify.telegram import notify

    clip_id = int(payload["clip_id"])
    try:
        r = delete_clip_everywhere(clip_id)
    except NotAllowed as exc:
        notify(messages.build("⛔", f"Clip #{clip_id} not deleted", facts=[("💬", str(exc))]))
        return
    notify(
        messages.build(
            "🗑",
            f"Clip #{clip_id} deleted" if not r["failed"] else f"Clip #{clip_id}: delete partly failed",
            facts=[
                ("✅", f"Deleted on: {', '.join(r['deleted'])}" if r["deleted"] else None),
                ("⏹", f"{r['cancelled']} scheduled post(s) cancelled" if r["cancelled"] else None),
                ("⚠️", f"Delete by hand: {' · '.join(r['failed'])}" if r["failed"] else None),
            ],
            note=None if r["deleted"] or r["cancelled"] or r["failed"] else "Nothing was live for this clip.",
        )
    )


# ---------------------------------------------------------------- per platform


def _shot(page, name: str) -> Path:  # noqa: ANN001
    folder = paths.logs_dir() / "browser"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    try:
        page.screenshot(path=str(path))
    except Exception:
        pass
    return path


def _instagram(channel: str, url: str) -> bool:
    """The Reel's page → ⋯ → Delete → Delete; True when the page says it's gone."""
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        pause(5, 8)
        if _ig_gone(page):
            return True  # already deleted
        more = page.locator("svg[aria-label='More options']").first
        more.locator("xpath=ancestor::*[@role='button'][1]").first.click()
        pause(1.5, 2.5)
        page.get_by_role("button", name=re.compile(r"^Delete$")).first.click()
        pause(1.5, 2.5)
        page.locator("[role='dialog']").last.get_by_role("button", name=re.compile(r"^Delete$")).first.click()
        pause(4, 6)
        page.goto(url, wait_until="domcontentloaded")
        pause(4, 6)
        if _ig_gone(page):
            return True
        _shot(page, "delete_instagram_failed")
        return False


def _ig_gone(page) -> bool:  # noqa: ANN001
    return bool(re.search(r"isn't available|may have been removed", page.inner_text("body"), re.I))


def _tiktok(channel: str, url: str) -> bool:
    """TikTok Studio → Posts → the row linking to this video → ⋯ → Delete → Delete."""
    vid = re.search(r"/video/(\d+)", url or "")
    if not vid:
        return False
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=60_000)
        pause(8, 11)
        link = page.locator(f"a[href*='/video/{vid.group(1)}']").first
        if not link.count():
            return True  # not in the list (already deleted)
        row = link.locator("xpath=ancestor::div[.//button][3]")
        row.hover()
        pause(0.8, 1.5)
        row.locator("button").last.click()
        pause(1.5, 2.5)
        page.get_by_text(re.compile(r"^Delete$")).first.click()
        pause(1.5, 2.5)
        page.locator("button:visible", has_text=re.compile(r"^\s*Delete\s*$")).last.click()
        pause(5, 7)
        page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded")
        pause(8, 11)
        if page.locator(f"a[href*='/video/{vid.group(1)}']").count() == 0:
            return True
        _shot(page, "delete_tiktok_failed")
        return False


def _youtube(channel: str, url: str) -> bool:
    """YouTube Studio → Content (Shorts, then Videos) → the row with this video id → Options → Delete forever."""
    from samclips.services.posting.youtube import _channel_id

    vid = re.search(r"(?:shorts/|v=|youtu\.be/|/video/)([\w-]{11})", url or "")
    if not vid:
        return False
    vid_id = vid.group(1)
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_url(re.compile(r"/channel/UC"), timeout=30_000)
        except Exception:
            pass
        cid = _channel_id(page)
        lists_read = 0
        for tab in ("short", "upload"):
            for _ in range(3):  # Studio sometimes bounces back to the dashboard
                page.goto(f"https://studio.youtube.com/channel/{cid}/videos/{tab}", wait_until="load")
                try:
                    page.wait_for_selector("ytcp-video-row", timeout=20_000)
                    lists_read += 1
                    break
                except Exception:
                    if "/videos/" in page.url:
                        lists_read += 1  # the list opened, it's just empty
                        break
                    pause(2, 3)
            for row in page.locator("ytcp-video-row").all():
                if vid_id not in (row.inner_html() or ""):
                    continue
                row.hover()
                pause(0.8, 1.5)
                row.locator("[aria-label='Options']").first.evaluate("b => b.click()")
                pause(1.5, 2.5)
                page.locator("tp-yt-paper-item:visible, ytcp-text-menu [role='menuitem']:visible").filter(
                    has_text=re.compile(r"Delete forever", re.I)
                ).first.click()
                pause(1.5, 2.5)
                dialog = (
                    page.locator("ytcp-confirmation-dialog, ytcp-dialog")
                    .filter(has_text=re.compile("delete", re.I))
                    .last
                )
                dialog.locator("#confirm-checkbox, ytcp-checkbox-lit").first.click()
                pause(0.5, 1)
                dialog.locator("#confirm-button").first.click()
                pause(4, 6)
                log.info("YouTube: video %s deleted", vid_id)
                return True
        if lists_read == 2:
            return True  # both lists opened and the video isn't there (already deleted)
        _shot(page, "delete_youtube_failed")
        return False  # couldn't read Studio's lists → don't claim it's gone
