"""
posting/youtube.py — upload a clip as a YouTube Short (PLAN 6d).

    url = upload(channel_slug, video, title, description, tags, dry_run=True)

How (setting `youtube_upload_via`, Settings → Posting):
    browser (default)  YouTube Studio in the channel's bot browser — fills everything in like a person;
                       a dry run stops before Publish with a SCREENSHOT (like Instagram / TikTok)
    api                official YouTube Data API (videos.insert); needs `samclips youtube connect
                       <channel>` once. If the API fails or its daily quota is used up → Studio browser.

A vertical video ≤ 3 min becomes a Short automatically; "#Shorts" in the title/description helps.
(Reading view counts for the tracker still uses the API when it's connected — that's separate.)
"""

import json
import logging
import re
from pathlib import Path

from samclips import paths
from samclips.config import PROJECT_ROOT
from samclips.services.browser import healing
from samclips.services.browser.session import human_click, open_browser, pause
from samclips.services.posting.instagram import DryRun, PostError, _screenshot

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
GAMING = "20"  # YouTube category id

# YouTube Studio's elements (fallback upload path). Missing ones are repaired by browser/healing.py.
STUDIO = {
    "upload_icon": ["#upload-icon", "ytcp-icon-button#upload-icon"],
    "create": ["#create-icon", "ytcp-button#create-icon"],
    "upload_item": ["tp-yt-paper-item:has-text('Upload video')", "text=/^Upload videos?$/i"],
    "textbox": ["#textbox[contenteditable='true']"],
    "not_kids": ["tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']"],
    "next": ["#next-button"],
    "public": ["tp-yt-paper-radio-button[name='PUBLIC']"],
    "done": ["#done-button"],
}


def upload(channel: str, video: Path, title: str, description: str, tags: list[str], *, dry_run: bool = True) -> str:
    """Upload a Short: YouTube Studio in the browser (default), or the API when switched on. Returns the URL."""
    from samclips.config import get_settings

    title = _short_title(title)
    if get_settings().youtube_upload_via != "api":
        return _studio_upload(channel, video, title, description, dry_run=dry_run)
    try:
        return _api_upload(channel, video, title, description, tags, dry_run=dry_run)
    except DryRun:
        raise
    except Exception as exc:
        log.warning("YouTube API upload failed (%s) — using YouTube Studio in the browser instead", exc)
    return _studio_upload(channel, video, title, description, dry_run=dry_run)


# ---------------------------------------------------------------- 1. official API


def client_secret_file() -> Path:
    """The OAuth client file downloaded from Google Cloud (put it here once)."""
    return PROJECT_ROOT / "youtube_client_secret.json"


def _token_file(channel: str) -> Path:
    return paths.data_dir() / "youtube" / f"{channel}.json"


def connect(channel: str) -> str:
    """One-time Google sign-in for a channel (opens the browser for consent). Returns the channel title."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not client_secret_file().exists():
        raise FileNotFoundError(f"Put the Google OAuth client file at {client_secret_file()} first")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_file()), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    _token_file(channel).parent.mkdir(parents=True, exist_ok=True)
    _token_file(channel).write_text(creds.to_json(), encoding="utf-8")
    yt = _service(channel)
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    return items[0]["snippet"]["title"] if items else "(no channel)"


def _service(channel: str):  # noqa: ANN202
    """An authorised YouTube API client for the channel (token refreshed automatically)."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    token = _token_file(channel)
    if not token.exists():
        raise PermissionError(f"YouTube API not connected for {channel} (`samclips youtube connect {channel}`)")
    creds = Credentials.from_authorized_user_info(json.loads(token.read_text(encoding="utf-8")), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token.write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _api_upload(channel: str, video: Path, title: str, description: str, tags: list[str], *, dry_run: bool) -> str:
    from googleapiclient.http import MediaFileUpload

    yt = _service(channel)  # raises if not connected → fallback
    body = {
        "snippet": {"title": title, "description": description, "tags": tags[:15], "categoryId": GAMING},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    if dry_run:
        log.info("YouTube API dry run: would upload %s as %r", video.name, title)
        raise DryRun(video)
    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True)
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:  # resumable upload in 8 MB pieces (survives slow connections)
        _status, response = request.next_chunk()
    return f"https://youtube.com/shorts/{response['id']}"


# ---------------------------------------------------------------- 2. fallback: YouTube Studio in the browser


def _studio_upload(channel: str, video: Path, title: str, description: str, *, dry_run: bool) -> str:
    """Upload through studio.youtube.com in the channel's bot browser (screenshot on any failure)."""
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            return _studio_steps(page, channel, video, title, description, dry_run=dry_run)
        except (DryRun, PostError, healing.Healed):
            raise
        except Exception as exc:
            shot = _screenshot(page, "youtube_failed")
            raise PostError(
                f"YouTube Studio step failed ({str(exc).splitlines()[0][:150]}) — screenshot: {shot}"
            ) from exc


def _studio_steps(page, channel: str, video: Path, title: str, description: str, *, dry_run: bool) -> str:  # noqa: ANN001
    """The Studio upload clicks (page = the channel browser's tab)."""
    if True:
        page.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=60_000)
        pause(5, 8)
        if "accounts.google.com" in page.url:
            raise PostError(f"logged out of YouTube — run `samclips browser login {channel}`")
        # One-time popups on new channels ("Welcome to YouTube Studio" → Continue) block every click
        for _ in range(3):
            welcome = page.get_by_role("button", name=re.compile(r"^(continue|got it|dismiss|close)$", re.I)).first
            if welcome.count() and welcome.is_visible():
                human_click(welcome)
                pause(1, 2)
            else:
                break
        live = not dry_run  # a real upload: repairs must pass a dry run first (healing.Healed)
        # Upload: the arrow icon next to "Channel dashboard", else Create → Upload videos
        upload_icon = healing.find(page, "youtube_studio", "upload_icon", STUDIO["upload_icon"], 3000)
        if upload_icon is not None:
            human_click(upload_icon)
        else:
            human_click(_need(page, live, "create", 10_000, "Create button"))
            pause(1, 2)
            human_click(_need(page, live, "upload_item", 5000, "'Upload videos' menu item"))
        pause(2, 3)
        page.locator("input[type='file']").first.set_input_files(str(video))
        pause(6, 9)
        # Unverified channels get a small daily cap: "Daily upload limit reached … verify or wait 24 hours"
        if "daily upload limit reached" in page.inner_text("body").lower():
            _close_upload_dialog(page)
            raise UploadLimit("YouTube's daily upload limit is reached (verify the channel to lift it)")
        # Title + description (contenteditable boxes; the title is pre-filled with the file name)
        _need(page, live, "textbox", 60_000, "title text box")
        boxes = page.locator(healing.selectors("youtube_studio", "textbox", STUDIO["textbox"])[0])
        _replace_text(page, boxes.nth(0), title)
        pause(0.8, 1.5)
        _replace_text(page, boxes.nth(1), description)
        pause(1, 2)
        # Audience: not made for kids
        not_kids = _need(page, live, "not_kids", 15_000, "'No, it's not made for kids' option")
        not_kids.scroll_into_view_if_needed()
        human_click(not_kids)
        pause(1, 2)
        # Next × 3 (Details → Video elements → Checks → Visibility)
        for _ in range(3):
            human_click(_need(page, live, "next", 15_000, "Next button"))
            pause(2, 4)
        human_click(_need(page, live, "public", 15_000, "'Public' visibility option"))
        pause(1, 2)
        # The new video's link: in the dialog's side panel — often scrolled out of view, so read it
        # from the page itself (posting/links.py); the panel's <a> is the fallback
        from samclips.services.posting.links import LinkPending, youtube_link_in_page

        link = page.locator("a.style-scope.ytcp-video-info, span.video-url-fadeable a").first
        url = youtube_link_in_page(page) or (link.get_attribute("href") if link.count() else None)
        shot = _screenshot(page, "youtube_ready")
        if dry_run:
            _need(page, live, "done", 10_000, "Publish button")  # checked, not clicked
            # Studio saved the upload as a PRIVATE DRAFT the moment the file went up → delete exactly
            # that draft again, so dry runs leave nothing on the channel
            channel_id = _channel_id(page)
            _close_upload_dialog(page)
            if not delete_draft(page, channel_id, title):
                log.warning("YouTube dry run: couldn't delete the draft %r — delete it in Studio by hand", title)
            raise DryRun(shot)
        human_click(_need(page, live, "done", 10_000, "Publish button"))
        pause(5, 8)
        url = url or youtube_link_in_page(page)  # Studio's "Video published" box shows it too
        if not url:
            # It IS live — the publisher looks it up on the channel by its title (posting/links.py)
            raise LinkPending("published, but the video link wasn't shown")
        vid = re.search(r"(?:youtu\.be/|v=|shorts/)([\w-]{11})", url)
        return f"https://youtube.com/shorts/{vid.group(1)}" if vid else url


# ---------------------------------------------------------------- dry-run drafts (checked 2026-11-21)


def _channel_id(page) -> str | None:  # noqa: ANN001
    """'UC…' from Studio's address (studio.youtube.com/channel/UC…/…)."""
    m = re.search(r"/channel/(UC[\w-]+)", page.url)
    return m.group(1) if m else None


def _close_upload_dialog(page) -> None:  # noqa: ANN001
    """Close the upload dialog (X) — the upload stays as a draft."""
    for sel in ("ytcp-uploads-dialog #close-button", "ytcp-uploads-dialog [aria-label='Close']"):
        btn = page.locator(sel).first
        try:
            if btn.count():
                btn.click(timeout=5000)
                pause(1.5, 2.5)
                return
        except Exception:
            continue
    page.keyboard.press("Escape")
    pause(1, 2)


def delete_draft(page, channel_id: str | None, title: str) -> bool:  # noqa: ANN001
    """
    Permanently delete ONE draft: the row on Content → Shorts (or Videos) whose title is exactly
    `title` AND whose status is "Draft" — published / private / unlisted videos are never touched.
    Studio's own steps: Delete video → tick "I understand…" → Delete draft video. True if deleted.
    """
    if not channel_id:
        return False
    for tab in ("short", "upload"):
        url = f"https://studio.youtube.com/channel/{channel_id}/videos/{tab}"
        # Studio sometimes bounces a fresh navigation back to the dashboard → try again (up to 3×)
        found = False
        for _ in range(3):
            page.goto(url, wait_until="load")
            try:  # the list loads late (seen: empty after 9 s) → wait for the first row
                page.wait_for_selector("ytcp-video-row", timeout=20_000)
                found = True
                break
            except Exception:
                if "/videos/" in page.url:
                    break  # really on the list, it's just empty
                pause(2, 3)
        if not found:
            continue  # nothing on this tab
        pause(2, 3)
        rows = page.locator("ytcp-video-row")
        for i in range(rows.count()):
            row = rows.nth(i)
            try:
                name = row.locator("#video-title").first.inner_text().strip()
                status = row.inner_text()
            except Exception:
                continue
            if name != title.strip() or "Draft" not in status:
                continue
            # The row's "Delete video" button only shows on hover → click it from the page itself
            row.locator("[aria-label='Delete video']").first.evaluate("b => b.click()")
            pause(1.5, 2.5)
            dialog = page.locator("ytcp-confirmation-dialog")
            dialog.locator("#confirm-checkbox").first.click()
            pause(0.5, 1)
            dialog.locator("#confirm-button").first.click()
            pause(3, 5)
            log.info("YouTube dry run: draft %r deleted", title)
            return True
    return False


def delete_drafts(channel: str, titles: list[str]) -> list[str]:
    """Delete these drafts (exact titles, status Draft only) in the channel's bot browser. Returns the deleted ones."""
    deleted = []
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=60_000)
        try:  # Studio moves to /channel/UC… a moment after loading (slow sometimes → no channel id)
            page.wait_for_url(re.compile(r"/channel/UC"), timeout=30_000)
        except Exception:
            pass
        pause(2, 4)
        cid = _channel_id(page)
        for t in titles:
            if delete_draft(page, cid, t):
                deleted.append(t)
    return deleted


def _need(page, live: bool, key: str, wait_ms: int, what: str):  # noqa: ANN001, ANN202
    """A Studio element (saved repairs first); missing → repaired by Claude, else stop with a screenshot."""
    loc = healing.find(page, "youtube_studio", key, STUDIO[key], wait_ms)
    if loc is None:
        loc = healing.repair(page, "youtube_studio", key, what, STUDIO[key], live=live)
    if loc is None:
        shot = _screenshot(page, "youtube_failed")
        raise PostError(f"couldn't find the {what} in YouTube Studio (page changed?) — screenshot: {shot}")
    return loc


class UploadLimit(PostError):
    """YouTube: "Daily upload limit reached" — no uploads on this channel for ~24 h."""


def _replace_text(page, box, text: str) -> None:  # noqa: ANN001
    """Clear a Studio text box and type `text` like a person."""
    human_click(box)
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    pause(0.3, 0.8)
    for i, line in enumerate(text.split("\n")):
        if i:
            page.keyboard.press("Enter")
        page.keyboard.type(line, delay=30)
    _close_suggestions(page)


def _close_suggestions(page) -> None:  # noqa: ANN001
    """
    Text ending in a #hashtag opens Studio's hashtag suggestion list (#funny, #funnyvideo …), which
    covers the options below it ("No, it's not made for kids") — a click there then waits forever
    (2026-11-22). A space ends the hashtag and closes the list; if one is still open, clicking the
    dialog's "Details" step header (where we already are) closes it without changing anything.
    """
    page.keyboard.type(" ", delay=30)
    pause(0.4, 0.8)
    listbox = page.locator("tp-yt-paper-listbox:visible, [role='listbox']:visible")
    if listbox.count():
        header = page.get_by_text("Details", exact=True).first
        if header.count():
            from samclips.services.scout.brief import _click_at

            _click_at(page, header)
            pause(0.4, 0.8)


def _short_title(title: str) -> str:
    """YouTube titles: ≤ 100 chars, '#Shorts' added when it fits (helps Shorts placement)."""
    title = (title or "GTA 6 clip").strip()
    if "#shorts" not in title.lower() and len(title) + 8 <= 100:
        title = f"{title} #Shorts"
    return title[:100]
