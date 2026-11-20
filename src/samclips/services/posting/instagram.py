"""
posting/instagram.py — post a clip as a Reel from instagram.com in the channel's bot browser (PLAN 6f).

The website has no separate Reel button: every video posted through Create → Post becomes a Reel.
The crop step defaults to a square — "Select crop → Original" keeps our full 9:16.

    url = post_reel(channel_slug, handle, video, caption, dry_run=True)

dry_run: fills everything in, stops BEFORE "Share", saves a screenshot (returned via DryRun).
Stops on logged-out / unexpected pages with a screenshot (selectors live in SELECTORS).
Self-healing (browser/healing.py): a missing button is looked up again by Claude from a screenshot;
during a REAL post a repair stops the post (Healed) so the publisher can check it with a dry run first.
"""

import logging
import re
import time
from pathlib import Path

from samclips import paths
from samclips.services.browser import healing
from samclips.services.browser.session import human_click, open_browser, pause

log = logging.getLogger(__name__)

SELECTORS = {
    # The sidebar's create icon (labelled "Post" in the 2026 layout; "New post" earlier)
    "create": ["svg[aria-label='Post']", "svg[aria-label='New post']", "svg[aria-label='Create']"],
    # Older layout: Create opens a small menu → "Post" (searched only INSIDE a menu/dialog)
    "post_item": ["[role='menu'] span:text-is('Post')", "[role='dialog'] span:text-is('Post')"],
    "file_input": ["input[type='file'][accept*='video']", "input[type='file']"],
    "ok": ["button:text-is('OK')"],  # "Video posts are now shared as reels"
    "select_crop": ["svg[aria-label='Select crop']", "button:has(svg[aria-label='Select crop'])"],
    "original": ["span:text-is('Original')", "div[role='button']:has-text('Original')"],
    "next": ["div[role='button']:text-is('Next')", "button:text-is('Next')"],
    "caption": ["div[aria-label='Write a caption...']", "div[contenteditable='true'][role='textbox']"],
    "share": ["div[role='button']:text-is('Share')", "button:text-is('Share')"],
    "shared": ["text=/reel has been shared|post has been shared|Reel shared/i"],
    "logged_out": ["input[name='username']", "text=/Log in to Instagram|Log into Instagram/i"],
}


class PostError(RuntimeError):
    """Posting stopped (logged out, page changed, upload failed). The message says why."""


class DryRun(Exception):
    """Dry run finished just before Share; `.screenshot` shows the filled-in post."""

    def __init__(self, screenshot: Path):
        super().__init__(f"dry run — stopped before Share ({screenshot})")
        self.screenshot = screenshot


def post_reel(channel: str, handle: str, video: Path, caption: str, *, dry_run: bool = True) -> str:
    """Post `video` as a Reel on @handle; returns the Reel's URL. Raises DryRun / PostError."""
    live = not dry_run  # a real post: repairs must be checked by a dry run before going on
    with open_browser(channel) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=60_000)
        pause(4, 7)
        if _first(page, "logged_out", 2000):
            raise PostError(f"logged out of Instagram — run `samclips browser login {channel}`")
        _dismiss_popups(page)
        # 1. Create → Post
        human_click(_need(page, live, "create", 15_000, "Create button"))
        pause(1.5, 2.5)
        # 2026 layout: the upload dialog opens directly; older: a menu with "Post" first
        if _first(page, "file_input", 4000, visible=False) is None:
            item = _first(page, "post_item", 3000)
            if item:
                human_click(item)
                pause(1, 2)
        # 2. Choose the file (the dialog's hidden file input)
        file_input = _first(page, "file_input", 10_000, visible=False)
        if file_input is None:
            _fail(page, "no file input in the Create dialog")
        file_input.set_input_files(str(video))
        pause(3, 5)
        ok = _first(page, "ok", 4000)
        if ok:
            human_click(ok)
            pause(1, 2)
        # 3. Crop: Original (keep the full 9:16 instead of a square)
        human_click(_need(page, live, "select_crop", 30_000, "Select crop button"))
        pause(0.8, 1.5)
        human_click(_need(page, live, "original", 5000, "'Original' crop option"))
        pause(1, 2)
        # 4. Next (crop) → Next (edit/filters)
        for step in ("crop", "edit"):
            human_click(_need(page, live, "next", 15_000, f"Next button ({step})"))
            pause(2, 4)
        # 5. Caption (typed like a person; long captions pasted in pieces)
        box = _need(page, live, "caption", 15_000, "caption box")
        human_click(box)
        _type_caption(page, caption)
        pause(1.5, 3)
        shot = _screenshot(page, "instagram_ready")
        if dry_run:
            # A dry run also checks the Share button is there (without clicking it), so a dry run
            # that passes proves every step of a real post would work
            _need(page, live, "share", 10_000, "Share button")
            raise DryRun(shot)
        # 6. Share and wait for the upload to finish
        human_click(_need(page, live, "share", 10_000, "Share button"))
        if not _first(page, "shared", 300_000):
            _fail(page, "Instagram didn't confirm the Reel was shared within 5 min")
        pause(3, 5)
        return _latest_reel_url(page, handle)


# ---------------------------------------------------------------- helpers


def _type_caption(page, caption: str) -> None:  # noqa: ANN001
    """Type the caption at human speed (lines kept; hashtags typed too)."""
    for i, line in enumerate(caption.split("\n")):
        if i:
            page.keyboard.press("Shift+Enter")
        page.keyboard.type(line, delay=35)
    # A final space closes Instagram's hashtag suggestion list (seen in the first dry run), so the
    # Share click can't pick a suggestion instead
    page.keyboard.type(" ", delay=35)


def _latest_reel_url(page, handle: str) -> str:  # noqa: ANN001
    """The newest Reel on the profile (= the one just shared)."""
    page.goto(f"https://www.instagram.com/{handle.lstrip('@')}/reels/", wait_until="domcontentloaded")
    pause(4, 6)
    href = page.evaluate("() => (document.querySelector(\"a[href*='/reel/']\") || {}).getAttribute?.('href')")
    if not href:
        raise PostError("shared, but couldn't find the new Reel's link on the profile")
    code = re.search(r"/reel/([\w-]+)", href)
    return f"https://www.instagram.com/reel/{code.group(1)}/" if code else f"https://www.instagram.com{href}"


def _dismiss_popups(page) -> None:  # noqa: ANN001
    """'Turn on notifications' / 'Save login info' → Not now."""
    for _ in range(2):
        btn = page.get_by_role("button", name=re.compile(r"^not now$", re.I)).first
        try:
            if btn.count() and btn.is_visible():
                human_click(btn)
                pause(0.8, 1.5)
        except Exception:
            return


def _first(page, key: str, wait_ms: int, visible: bool = True):  # noqa: ANN001, ANN202
    """First element matching any selector for `key` — saved repairs first (None after `wait_ms`)."""
    return healing.find(page, "instagram", key, SELECTORS[key], wait_ms, visible)


def _need(page, live: bool, key: str, wait_ms: int, what: str):  # noqa: ANN001, ANN202
    """
    Like _first, but a missing element is REPAIRED (Claude + screenshot, browser/healing.py); if that
    fails too, the post stops with a screenshot. live=True → a repair raises healing.Healed.
    """
    loc = _first(page, key, wait_ms)
    if loc is None:
        loc = healing.repair(page, "instagram", key, what, SELECTORS[key], live=live)
    if loc is None:
        _fail(page, f"couldn't find the {what} (Instagram's page may have changed)")
    return loc


def _fail(page, reason: str) -> None:  # noqa: ANN001
    shot = _screenshot(page, "instagram_failed")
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
