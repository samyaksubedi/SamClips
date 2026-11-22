"""
posting/tiktok.py — post a clip on TikTok from TikTok Studio's web upload, in the channel's bot browser
(PLAN 6e; checked 2026-11-21 on @clippedinvix).

    url = post_video(channel_slug, handle, video, caption, dry_run=True)

Steps: tiktok.com/tiktokstudio/upload → hidden file input → wait for "Uploaded" → close the
"New editing features" / "Turn on automatic content checks?" pop-ups (Got it / Cancel — we never
change account settings) → clear the description (TikTok pre-fills the file name) → type the caption
→ Post → the new video's link from the profile.

dry_run: fills everything in, checks the Post button is there, saves a screenshot, then DISCARDS the
upload (nothing is posted, no draft stays behind) and raises DryRun.
Stops on logged-out / captcha / unexpected pages with a screenshot. Self-healing like Instagram
(browser/healing.py, script name "tiktok"): a repair during a REAL post raises healing.Healed so the
publisher checks it with a dry run first.

Not possible on the web: adding a campaign SOUND (sound/music campaigns → post from the phone).
"""

import logging
import re
import time
from pathlib import Path

from samclips import paths
from samclips.services.browser import healing
from samclips.services.browser.session import human_click, open_browser, pause
from samclips.services.posting.instagram import DryRun, PostError

log = logging.getLogger(__name__)

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload?from=webapp"
SCRIPT = "tiktok"

SELECTORS = {
    "file_input": ["input[type='file'][accept*='video']", "input[type='file']"],
    # "Uploaded（52.78MB）" in the upload status box once the file is on TikTok's servers
    "uploaded": ["[data-e2e='upload_status_container']:has-text('Uploaded')", "text=/Uploaded/"],
    "caption": [
        "[data-e2e='caption_container'] [contenteditable='true']",
        "div.public-DraftEditor-content[contenteditable='true']",
    ],
    "post": ["[data-e2e='post_video_button']", "button:text-is('Post')"],
    "discard": ["[data-e2e='discard_post_button']", "button:text-is('Discard')"],
    # Confirm dialog after Discard ("Discard this post?" → Discard)
    "discard_confirm": ["[role='dialog'] button:text-is('Discard')", "div[class*='modal'] button:text-is('Discard')"],
    # Success: TikTok shows a toast / moves to the content list
    "posted": ["text=/Your video has been uploaded|Video published|Your video is being uploaded|Manage your posts/i"],
    "logged_out": ["text=/Log in to TikTok/i", "[data-e2e='top-login-button']"],
    "captcha": ["#captcha-verify-image", "text=/Verify to continue|Drag the slider|Select 2 objects/i"],
}
# Pop-ups that can cover the form: "New editing features added → Got it", "Turn on automatic content
# checks? → Cancel" (Cancel = don't change settings), "Continue to post?" etc. — closed when present
_POPUP_BUTTONS = ("Got it", "Cancel", "Not now", "Close")


def post_video(channel: str, handle: str, video: Path, caption: str, *, dry_run: bool = True) -> str:
    """Post `video` on TikTok as @handle; returns the video's URL. Raises DryRun / PostError."""
    live = not dry_run  # a real post: repairs must be proven by a dry run first (healing.Healed)
    started = time.time()  # the new video's id is newer than this (posting/links.py)
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60_000)
        pause(5, 8)
        _stop_if_blocked(page, channel)
        # 1. Choose the file (the page's hidden file input)
        file_input = _first(page, "file_input", 20_000, visible=False)
        if file_input is None:
            _fail(page, "no file input on TikTok Studio's upload page")
        file_input.set_input_files(str(video))
        # 2. Wait until TikTok says "Uploaded" (big files: up to 10 min)
        if _first(page, "uploaded", 600_000) is None:
            _fail(page, "the upload didn't finish within 10 min")
        pause(2, 4)
        _close_popups(page)
        # 3. Description: TikTok pre-fills the file name → clear it, type our caption like a person
        box = _need(page, live, "caption", 15_000, "description box")
        human_click(box)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        pause(0.5, 1)
        _type_caption(page, caption)
        pause(1.5, 3)
        _close_popups(page)
        post = _need(page, live, "post", 10_000, "Post button")
        post.scroll_into_view_if_needed()
        shot = _screenshot(page, "tiktok_ready")
        if dry_run:
            # Proven: every step up to Post works. Now throw the upload away so no draft stays behind.
            _discard(page)
            raise DryRun(shot)
        # 4. Post and wait for TikTok to confirm
        human_click(post)
        pause(3, 5)
        _close_popups(page)  # e.g. "Continue to post?" after the content check
        if _first(page, "posted", 180_000) is None and "upload" in page.url:
            _fail(page, "TikTok didn't confirm the post within 3 min")
        pause(4, 6)
        return _latest_video_url(page, handle, started)


# ---------------------------------------------------------------- helpers


def _type_caption(page, caption: str) -> None:  # noqa: ANN001
    """Type the caption at human speed; a space after each #tag / @mention closes TikTok's suggestion list."""
    for i, line in enumerate(caption.split("\n")):
        if i:
            page.keyboard.press("Enter")
        for word in re.split(r"(\s+)", line):
            page.keyboard.type(word, delay=30)
            if word.startswith(("#", "@")):
                pause(0.6, 1.0)  # the suggestion list opens; the next space/word closes it
    page.keyboard.type(" ", delay=30)


def _close_popups(page) -> None:  # noqa: ANN001
    """Close the small pop-ups that can cover the form (never 'Turn on' — that changes settings)."""
    for _ in range(3):
        closed = False
        for name in _POPUP_BUTTONS:
            btn = page.get_by_role("button", name=re.compile(rf"^{re.escape(name)}$", re.I)).first
            try:
                if btn.count() and btn.is_visible():
                    # "Cancel" only inside a dialog (never the form's own buttons)
                    if (
                        name == "Cancel"
                        and not btn.locator("xpath=ancestor::*[@role='dialog' or contains(@class,'modal')]").count()
                    ):
                        continue
                    human_click(btn)
                    pause(0.6, 1.2)
                    closed = True
            except Exception:  # element went away while checking — fine
                continue
        if not closed:
            return


def _discard(page) -> None:  # noqa: ANN001
    """Dry run clean-up: Discard → confirm (best effort; nothing was posted either way)."""
    try:
        btn = _first(page, "discard", 5000)
        if btn is None:
            return
        human_click(btn)
        pause(1, 2)
        confirm = _first(page, "discard_confirm", 5000)
        if confirm is not None:
            human_click(confirm)
            pause(1, 2)
    except Exception:
        log.debug("TikTok dry run: discard clean-up failed", exc_info=True)


def _latest_video_url(page, handle: str, started: float) -> str:  # noqa: ANN001
    """
    The video just posted: the newest one on the profile created after `started` (TikTok ids carry
    their creation time, so an older / pinned video is never taken). The profile can take a minute
    to list it → 3 looks; still missing → LinkPending (the publisher keeps looking, posting/links.py).
    """
    from samclips.services.posting.links import LinkPending, tiktok_newest

    user = handle.lstrip("@")
    for _ in range(3):
        page.goto(f"https://www.tiktok.com/@{user}", wait_until="domcontentloaded", timeout=60_000)
        pause(5, 8)
        url = tiktok_newest(page, user, started)
        if url:
            return url
        pause(15, 20)
    raise LinkPending("posted, but the new video isn't on the profile yet (still processing)")


def _stop_if_blocked(page, channel: str) -> None:  # noqa: ANN001
    """Logged out / captcha → stop (never solve a captcha or type a password)."""
    if _first(page, "logged_out", 2500):
        raise PostError(f"logged out of TikTok — run `samclips browser login {channel}`")
    if _first(page, "captcha", 1500):
        _fail(page, "TikTok shows a captcha — solve it by hand in `samclips browser login " + channel + "`")


def _first(page, key: str, wait_ms: int, visible: bool = True):  # noqa: ANN001, ANN202
    """First element matching any selector for `key` — saved repairs first (None after `wait_ms`)."""
    return healing.find(page, SCRIPT, key, SELECTORS[key], wait_ms, visible)


def _need(page, live: bool, key: str, wait_ms: int, what: str):  # noqa: ANN001, ANN202
    """Like _first, but a missing element is repaired (Claude + screenshot); else the post stops."""
    loc = _first(page, key, wait_ms)
    if loc is None:
        loc = healing.repair(page, SCRIPT, key, what, SELECTORS[key], live=live)
    if loc is None:
        _fail(page, f"couldn't find the {what} (TikTok's page may have changed)")
    return loc


def _fail(page, reason: str) -> None:  # noqa: ANN001
    shot = _screenshot(page, "tiktok_failed")
    raise PostError(f"{reason} — screenshot: {shot}")


def _screenshot(page, name: str) -> Path:  # noqa: ANN001
    folder = paths.logs_dir() / "browser"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    try:
        page.screenshot(path=str(path))
    except Exception:  # page gone
        pass
    return path
