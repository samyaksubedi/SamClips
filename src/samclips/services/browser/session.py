"""
browser/session.py — bot browsers: one separate Brave per account (PLAN 4.2).

    with open_browser("ask") as ctx:      # Brave on C:\\SamClipsData\\browser\\ask
        page = ctx.new_page()
        ...

* Each name has its OWN data folder → its own logins; the user's personal Brave is never touched
  and stays usable at the same time.
* One job per browser at a time (a lock file); different browsers can run in parallel.
* Opens only when enough RAM is free (RAM guard), closes right after the task.
* Human pace helpers (pause / human_type / human_click). Normal automation only — no tricks to
  hide that it's automated.
"""

import contextlib
import logging
import os
import random
import time
from collections.abc import Iterator

import psutil

from samclips import paths
from samclips.config import get_settings
from samclips.core.resources import wait_for_ram

log = logging.getLogger(__name__)


class BrowserBusy(RuntimeError):
    """This bot browser is already used by another job (or the login window is open)."""


class NoRAM(RuntimeError):
    """Not enough free RAM to open a bot browser (the job is postponed)."""


@contextlib.contextmanager
def open_browser(name: str, *, need_ram: bool = True) -> Iterator["object"]:
    """
    Open the bot browser `name` (a Playwright persistent context on its own Brave data folder).
    Closed automatically afterwards. Raises BrowserBusy / NoRAM instead of waiting forever.
    """
    from playwright.sync_api import sync_playwright

    settings = get_settings()
    if not settings.brave_path.exists():
        raise FileNotFoundError(f"Brave not found at {settings.brave_path} (set SAMCLIPS_BRAVE_PATH)")
    if need_ram and not wait_for_ram(settings.browser_min_free_gb, f"bot browser '{name}'"):
        raise NoRAM(f"not enough free RAM for bot browser '{name}'")
    folder = paths.browser_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    with _lock(folder / "samclips.lock"), sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(folder),
            executable_path=str(settings.brave_path),
            headless=False,  # a real visible window, like a person using it
            no_viewport=True,  # use the window's own size
            args=["--no-first-run", "--no-default-browser-check", "--start-maximized"],
        )
        # Brave reopens the tabs from last time (it's a real profile) → keep ONE blank tab, so tabs
        # don't pile up run after run and every script starts from a clean window
        _tidy_tabs(ctx)
        try:
            yield ctx
        finally:
            with contextlib.suppress(Exception):
                _tidy_tabs(ctx)  # leave nothing for Brave to restore next time
                ctx.close()


def _tidy_tabs(ctx) -> None:  # noqa: ANN001 - Playwright BrowserContext
    """Close every tab except the first; point that one at a blank page."""
    pages = list(ctx.pages)
    for extra in pages[1:]:
        with contextlib.suppress(Exception):
            extra.close()
    if pages:
        with contextlib.suppress(Exception):
            pages[0].goto("about:blank")


def login(name: str, url: str) -> None:
    """
    Open bot browser `name`'s folder in a NORMAL Brave window (no automation attached) on `url`,
    and wait until the user closes it. The user logs in by hand; the login stays saved in that
    folder for the automated jobs. We never type passwords.

    Why not Playwright here: Google refuses sign-in in automation-controlled browsers
    ("This browser or app may not be secure"). A plain Brave window is a normal browser.
    """
    import subprocess

    settings = get_settings()
    folder = paths.browser_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    with _lock(folder / "samclips.lock"):
        # A separate --user-data-dir starts its own Brave instance, even while the user's Brave runs
        proc = subprocess.Popen(
            [str(settings.brave_path), f"--user-data-dir={folder}", "--no-first-run", "--no-default-browser-check", url]
        )
        log.info("Log in in the window that opened, then close it.")
        proc.wait()


# ---------------------------------------------------------------- human pace helpers


def pause(low: float = 0.6, high: float = 1.8) -> None:
    """Wait a random, human-like moment."""
    time.sleep(random.uniform(low, high))


def human_click(locator) -> None:  # noqa: ANN001 - Playwright Locator
    """Move to the element, hesitate briefly, click."""
    locator.scroll_into_view_if_needed()
    locator.hover()
    pause(0.3, 0.9)
    locator.click()


def human_type(locator, text: str) -> None:  # noqa: ANN001 - Playwright Locator
    """Type like a person: a delay per key, a little longer after punctuation/spaces."""
    locator.click()
    pause(0.3, 0.8)
    for ch in text:
        locator.press_sequentially(ch, delay=0)
        time.sleep(random.uniform(0.15, 0.35) if ch in " ,.?!" else random.uniform(0.03, 0.11))


# ---------------------------------------------------------------- lock


@contextlib.contextmanager
def _lock(path) -> Iterator[None]:  # noqa: ANN001 - Path
    """One job per bot browser. A lock left by a crashed process (dead pid) is taken over."""
    if path.exists():
        try:
            pid = int(path.read_text().strip() or 0)
        except ValueError:
            pid = 0
        if pid and psutil.pid_exists(pid) and pid != os.getpid():
            raise BrowserBusy(f"bot browser folder {path.parent.name} is in use (pid {pid})")
    path.write_text(str(os.getpid()))
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            path.unlink()
