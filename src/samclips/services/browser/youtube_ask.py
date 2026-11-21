"""
browser/youtube_ask.py — ask YouTube's built-in "Ask" (Gemini) for the best moments of a video.

    picks = ask_moments("https://www.youtube.com/watch?v=...", duration=3600)

Flow (PLAN: Idea — YouTube Ask, user decision 2026-11-20):
    1. open the video in the `ask` bot browser (its own Brave folder, logged in by the user once)
    2. let it load + play a few seconds, click "Ask", type the prompt at human speed, send
    3. wait until the answer stops growing, copy the panel text, close
    4. Claude turns the free text into JSON (start, end, type, reason, hook)
    5. → MomentPick list (picked_by="gemini"), which the pipeline gives to the judge with our own picks

Stops cleanly (no retries, Telegram alert) on: Google's "unusual traffic / I'm not a robot" page,
a logged-out browser, or a missing Ask button. Never solves captchas, never types passwords.
Low volume on purpose: at most `gemini_ask_per_day` videos a day, one at a time.
"""

import json
import logging
import re
import time
from datetime import date

from samclips import paths
from samclips.config import get_settings
from samclips.core import claude
from samclips.services.browser.session import human_click, human_type, open_browser, pause
from samclips.services.moments.service import MomentPick
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify

log = logging.getLogger(__name__)

# The prompt the user found working well (TikTok "Clipper Destination"), tidied
PROMPT = (
    "Find the 10 moments in this video most likely to go viral as a 30-60 second short. "
    "For each one give the start and end timestamp, a one line reason (funny, shocking, emotional "
    "or big reaction) and a 5 word hook caption. Sort from strongest to weakest."
)

# Where YouTube's UI pieces are. Several options each (YouTube changes its markup often);
# the first one that exists is used. Fix here when the page changes.
SELECTORS = {
    "ask_button": [
        "role=button[name=/^Ask$/i]",
        "button[aria-label='Ask']",
        "yt-button-view-model button:has-text('Ask')",
    ],
    "input": [
        "role=textbox[name=/ask/i]",
        "textarea[placeholder*='Ask' i]",
        "[contenteditable='true'][aria-label*='Ask' i]",
        "input[placeholder*='Ask' i]",
    ],
    "panel": [
        "ytd-engagement-panel-section-list-renderer[visibility='ENGAGEMENT_PANEL_VISIBILITY_EXPANDED']",
        "[target-id*='ask' i]",
    ],
    "signed_out": ["a[aria-label='Sign in']", "ytd-button-renderer a[href*='ServiceLogin']"],
}

ANSWER_TIMEOUT_SEC = 180  # Gemini on a long VOD can take a while
STABLE_SEC = 8  # the answer counts as finished when its text hasn't changed for this long

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_sec": {"type": "number"},
                    "end_sec": {"type": "number"},
                    "type": {"type": "string"},
                    "reason": {"type": "string"},
                    "hook": {"type": "string"},
                },
                "required": ["start_sec", "end_sec", "reason", "hook"],
            },
        }
    },
    "required": ["moments"],
}


class AskUnavailable(RuntimeError):
    """Ask can't be used right now (captcha page, logged out, no Ask button, daily limit)."""


def ask_moments(url: str, duration: float) -> list[MomentPick]:
    """Ask YouTube's Gemini for viral moments of `url` and return them as candidate picks."""
    _check_daily_limit()
    text = _ask_in_browser(url)
    _count_use()
    return parse_answer(text, duration)


def parse_answer(text: str, duration: float) -> list[MomentPick]:
    """Claude turns Gemini's free-text list into clean JSON; impossible times are dropped."""
    prompt = (
        "Below is an AI assistant's answer listing the best moments of a video "
        f"({duration / 60:.0f} min long). Extract every moment it lists, in the same order. "
        "Convert timestamps like 0:16:15 or 16:15 to seconds. Keep its reason and hook text.\n\n"
        f"ANSWER:\n{text[:12000]}"
    )
    out = claude.ask_json(prompt, PARSE_SCHEMA, purpose="gemini_parse")
    picks = []
    for rank, m in enumerate(out.get("moments", [])):
        start, end = float(m["start_sec"]), float(m["end_sec"])
        if not (0 <= start < end <= duration + 5):
            continue
        kind = str(m.get("type") or "").strip()
        picks.append(
            MomentPick(
                start=start,
                end=min(end, duration),
                hook=str(m.get("hook", "")).strip(),
                reason=f"GEMINI PICK #{rank + 1}{f' ({kind})' if kind else ''}: {str(m.get('reason', '')).strip()}",
                # Gemini sorted strongest first → a starting score the judge then re-rates
                score=max(60.0, 82.0 - rank * 2),
                picked_by="gemini",
            )
        )
    log.info("Gemini Ask: %d moments parsed", len(picks))
    return picks


# ---------------------------------------------------------------- browser part


def _ask_in_browser(url: str) -> str:
    """Open the video, ask, wait for the full answer, return the panel text."""
    with open_browser("ask") as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded")
        pause(3, 5)
        _stop_if_blocked(page)
        if _first(page, "signed_out", wait_ms=1500):
            # Tell the phone once a day; the clip carries on with Claude's picks alone
            notify(messages.ask_logged_out(), key="ask_logged_out", cooldown_sec=24 * 3600)
            raise AskUnavailable("the 'ask' bot browser is logged out — run `samclips browser login ask`")
        # Let the video load + play a moment, like a viewer would
        pause(4, 8)
        button = _first(page, "ask_button", wait_ms=15000)
        if button is None:
            _save_debug(page, "no_ask_button")
            raise AskUnavailable("no Ask button on this video/account")
        human_click(button)
        pause(1.5, 3)
        box = _first(page, "input", wait_ms=15000)
        if box is None:
            _save_debug(page, "no_input")
            raise AskUnavailable("Ask panel opened but no question box found")
        human_type(box, PROMPT)
        pause(0.5, 1.2)
        box.press("Enter")
        text = _wait_for_answer(page)
        pause(2, 4)  # read it for a moment before closing, like a person
        return text


def _wait_for_answer(page) -> str:  # noqa: ANN001
    """Poll the Ask panel until its text stops changing (answer finished) or the timeout."""
    deadline = time.time() + ANSWER_TIMEOUT_SEC
    last, last_change = "", time.time()
    while time.time() < deadline:
        time.sleep(2)
        panel = _first(page, "panel", wait_ms=0)
        text = panel.inner_text() if panel else ""
        if text != last:
            last, last_change = text, time.time()
        elif len(text) > len(PROMPT) + 200 and time.time() - last_change > STABLE_SEC:
            return text
    if len(last) > len(PROMPT) + 200:
        return last  # long enough to be useful even if it was still growing
    _save_debug(page, "no_answer")
    raise AskUnavailable("no answer from Ask within the time limit")


def _first(page, key: str, wait_ms: int):  # noqa: ANN001, ANN202
    """The first visible element for SELECTORS[key], waiting up to `wait_ms` in total (or None)."""
    deadline = time.time() + wait_ms / 1000
    while True:
        for sel in SELECTORS[key]:
            loc = page.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:  # bad selector for this page version → try the next one
                continue
        if time.time() >= deadline:
            return None
        time.sleep(0.5)


def _stop_if_blocked(page) -> None:  # noqa: ANN001
    """Google's 'unusual traffic / I'm not a robot' page → stop + alert (never solve it)."""
    # YouTube keeps navigating for a moment after load (redirects/consent) → wait, then read safely
    html = ""
    for _ in range(5):
        try:
            page.wait_for_load_state("load", timeout=15000)
            html = page.content()[:20000].lower()
            break
        except Exception:  # "page is navigating" → try again shortly
            time.sleep(2)
    if "/sorry/" in page.url or "recaptcha" in html:
        notify(
            messages.ask_blocked(),
            key="ask_captcha",
            cooldown_sec=3 * 3600,
        )
        raise AskUnavailable("Google's 'unusual traffic' check is showing (captcha) — paused")


def _save_debug(page, what: str) -> None:  # noqa: ANN001
    """Screenshot + HTML of a failure, so the selectors can be fixed quickly."""
    folder = paths.logs_dir() / "browser"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        page.screenshot(path=str(folder / f"ask_{what}_{stamp}.png"))
        (folder / f"ask_{what}_{stamp}.html").write_text(page.content(), encoding="utf-8")
    except Exception:  # the page may already be gone
        pass
    log.warning("Ask: %s — screenshot saved in %s", what, folder)


# ---------------------------------------------------------------- daily limit


def _usage_file():  # noqa: ANN202
    return paths.browser_dir("ask").parent / "ask_usage.json"


def _check_daily_limit() -> None:
    """At most `gemini_ask_per_day` Ask runs per day (low volume on a logged-in account)."""
    used = _read_usage().get(date.today().isoformat(), 0)
    if used >= get_settings().gemini_ask_per_day:
        raise AskUnavailable(f"daily Ask limit reached ({used})")


def _count_use() -> None:
    usage = _read_usage()
    today = date.today().isoformat()
    usage = {today: usage.get(today, 0) + 1}  # keep only today
    _usage_file().parent.mkdir(parents=True, exist_ok=True)
    _usage_file().write_text(json.dumps(usage), encoding="utf-8")


def _read_usage() -> dict:
    try:
        return json.loads(_usage_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_youtube(url: str) -> bool:
    """Ask only exists on YouTube videos."""
    return bool(re.search(r"(youtube\.com/(watch|live/)|youtu\.be/)", url or ""))
