"""
browser/healing.py — self-healing browser scripts (PLAN 6: "self-healing scripts").

Websites change their buttons; a script that looked for svg[aria-label='New post'] suddenly finds
nothing. Instead of failing until someone edits the code:

    1. the script asks find(page, "instagram", "create", defaults) — saved FIXES are tried first,
       then the selectors written in the code
    2. nothing matches → repair(): screenshot + a compact list of the page's clickable/typeable
       elements go to Claude: "find the <what> on this page; answer CSS/Playwright selectors"
    3. every proposed selector is TESTED on the live page (must match a visible element) —
       the first that works is saved as a TRIAL fix
    4. trial fixes become CONFIRMED only after a dry run gets all the way to the end with them
       (publisher.py: a real post that needed a repair stops, runs a dry run, then retries)

Fixes live in <data>/browser/selector_fixes.json:
    {"instagram": {"create": {"selectors": ["svg[aria-label='Create post']"], "status": "trial",
                              "what": "Create button", "found_at": "…"}}}

Limits: at most `heal_per_day` Claude repairs per day (Pro plan budget), and a key that couldn't be
repaired isn't retried for an hour. Everything is logged + reported to Telegram by the caller.
"""

import json
import logging
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from samclips import paths
from samclips.config import get_settings

log = logging.getLogger(__name__)

_lock = threading.Lock()  # the fixes file is read/written by one thread at a time
_failed_at: dict[str, float] = {}  # "script.key" → when a repair last failed (1-hour pause)
_repaired_now = threading.local()  # what was repaired during the current run (see take_repaired)
RETRY_FAILED_AFTER_SEC = 3600


class Healed(Exception):
    """A REAL post needed a repair → stop; the caller dry-runs with the fix, then retries."""

    def __init__(self, script: str, key: str, selector: str):
        super().__init__(f"{script}: repaired '{key}' → {selector} (needs a dry-run check first)")
        self.script, self.key, self.selector = script, key, selector


# ---------------------------------------------------------------- the fixes file


def fixes_file() -> Path:
    """Where repaired selectors are saved."""
    return paths.data_dir() / "browser" / "selector_fixes.json"


def _load() -> dict:
    try:
        return json.loads(fixes_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    fixes_file().parent.mkdir(parents=True, exist_ok=True)
    fixes_file().write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def selectors(script: str, key: str, defaults: list[str]) -> list[str]:
    """Saved fixes for this element first (confirmed, then trial), then the code's own selectors."""
    with _lock:
        fix = _load().get(script, {}).get(key)
    extra = list(fix["selectors"]) if fix else []
    return extra + [s for s in defaults if s not in extra]


def save_fix(script: str, key: str, selector: str, what: str) -> None:
    """Remember a repaired selector as a TRIAL (confirm() after a successful dry run)."""
    with _lock:
        data = _load()
        data.setdefault(script, {})[key] = {
            "selectors": [selector],
            "status": "trial",
            "what": what,
            "found_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        _save(data)


def confirm(script: str) -> list[str]:
    """A dry run finished with this script's trial fixes → mark them confirmed. Returns their keys."""
    with _lock:
        data = _load()
        keys = [k for k, v in data.get(script, {}).items() if v.get("status") == "trial"]
        for k in keys:
            data[script][k]["status"] = "confirmed"
        if keys:
            _save(data)
    return keys


def discard_trials(script: str) -> list[str]:
    """A dry run with trial fixes still failed → forget them (the code's selectors stay)."""
    with _lock:
        data = _load()
        keys = [k for k, v in data.get(script, {}).items() if v.get("status") == "trial"]
        for k in keys:
            del data[script][k]
        if keys:
            _save(data)
    return keys


def all_fixes() -> dict:
    """Everything saved (for the CLI / dashboard)."""
    with _lock:
        return _load()


def clear(script: str) -> int:
    """Forget every repair of one script; returns how many were removed."""
    with _lock:
        data = _load()
        removed = len(data.pop(script, {}))
        _save(data)
    return removed


def take_repaired() -> list[tuple[str, str, str]]:
    """(script, key, selector) repaired during this thread's current run — and reset the list."""
    items = list(getattr(_repaired_now, "items", []))
    _repaired_now.items = []
    return items


# ---------------------------------------------------------------- finding elements


def find(page, script: str, key: str, defaults: list[str], wait_ms: int, visible: bool = True):  # noqa: ANN001, ANN201
    """First element matching any selector (fixes first) within `wait_ms`; None if none matches."""
    candidates = selectors(script, key, defaults)
    deadline = time.time() + wait_ms / 1000
    while True:
        for sel in candidates:
            loc = page.locator(sel).first
            try:
                if loc.count() and (not visible or loc.is_visible()):
                    return loc
            except Exception:  # invalid selector / page navigating → try the next
                continue
        if time.time() >= deadline:
            return None
        time.sleep(0.4)


def repair(page, script: str, key: str, what: str, defaults: list[str], *, live: bool):  # noqa: ANN001, ANN201
    """
    Ask Claude for a new selector for `what`, test it on the page, save it as a trial fix.

    Returns the working Locator, or None when it couldn't be repaired.
    live=True (a REAL post) → raises Healed after saving, so the caller verifies with a dry run first.
    """
    tag = f"{script}.{key}"
    if time.time() - _failed_at.get(tag, 0) < RETRY_FAILED_AFTER_SEC:
        return None  # failed recently → don't spend Claude calls again so soon
    if not _budget_left():
        log.warning("Self-healing: daily repair limit reached — not repairing %s", tag)
        return None
    try:
        proposals = _ask_claude(page, script, what, defaults)
    except Exception as exc:  # Claude unavailable / limit → plain failure (the caller reports it)
        log.warning("Self-healing: Claude couldn't help with %s: %s", tag, exc)
        _failed_at[tag] = time.time()
        return None
    for sel in proposals:
        loc = _test(page, sel)
        if loc is None:
            continue
        save_fix(script, key, sel, what)
        log.warning("Self-healing: %s repaired → %s (trial until a dry run passes)", tag, sel)
        items = getattr(_repaired_now, "items", [])
        items.append((script, key, sel))
        _repaired_now.items = items
        if live:
            raise Healed(script, key, sel)
        return loc
    log.warning("Self-healing: none of Claude's selectors for %s worked: %s", tag, proposals)
    _failed_at[tag] = time.time()
    return None


def _test(page, selector: str):  # noqa: ANN001, ANN202
    """The selector's first visible match, or None (a selector must point at something real)."""
    try:
        loc = page.locator(selector)
        n = loc.count()
        if n == 0 or n > 20:  # nothing, or something far too generic ("div")
            return None
        for i in range(n):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    except Exception:  # invalid selector syntax
        return None
    return None


# ---------------------------------------------------------------- asking Claude


# The page's elements a person could click or type into, compact (JS runs in the page)
_DIGEST_JS = """
() => {
  const out = [];
  const sel = 'a,button,input,textarea,select,[role],[contenteditable="true"],[aria-label],svg[aria-label],label';
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;                       // invisible
    const attrs = {};
    for (const a of ['id','name','type','role','aria-label','placeholder','title','data-testid','href','accept']) {
      const v = el.getAttribute(a); if (v) attrs[a] = v.slice(0, 80);
    }
    const text = (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
    out.push({tag: el.tagName.toLowerCase(), text, ...attrs,
              cls: (el.getAttribute('class') || '').split(/\\s+/).slice(0, 3).join(' ')});
    if (out.length >= 350) break;
  }
  return out;
}
"""

_SCHEMA = {
    "type": "object",
    "properties": {
        "selectors": {
            "type": "array",
            "items": {"type": "string"},
            "description": "1-4 Playwright selectors for the element, most reliable first",
        },
        "reason": {"type": "string"},
    },
    "required": ["selectors"],
}

_PROMPT = """A browser automation script can't find an element on this web page any more (the site changed).

Element we need: {what}
Selectors that used to work (all fail now):
{old}

Page URL: {url}
The page's visible clickable / typeable elements (JSON, one per line):
{digest}

The screenshot of the page is attached: {shot}

Give 1-4 Playwright selectors that match exactly this element, most reliable first.
Prefer stable attributes (aria-label, role + name, placeholder, data-testid, input type) over
CSS class names, which change often. Playwright syntax is allowed, e.g.
  svg[aria-label='New post']   button:text-is('Next')   [role='button']:has-text('Share')
If the element really isn't on this page, return an empty list."""


def _ask_claude(page, script: str, what: str, defaults: list[str]) -> list[str]:  # noqa: ANN001
    """Screenshot + element list → Claude → proposed selectors (not yet tested)."""
    from samclips.core import claude

    folder = paths.logs_dir() / "browser"
    folder.mkdir(parents=True, exist_ok=True)
    shot = folder / f"heal_{script}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    page.screenshot(path=str(shot))
    elements = page.evaluate(_DIGEST_JS)
    digest = "\n".join(json.dumps(e, ensure_ascii=False) for e in elements)
    prompt = _PROMPT.format(
        what=what, old="\n".join(f"  {s}" for s in defaults), url=page.url, digest=digest[:30_000], shot=shot
    )
    answer = claude.ask_json(prompt, _SCHEMA, purpose=f"heal_selector {script}", images=[shot])
    _count_use()
    return [s.strip() for s in answer.get("selectors", []) if isinstance(s, str) and s.strip()][:4]


# ---------------------------------------------------------------- daily budget


def _budget_file() -> Path:
    return paths.data_dir() / "browser" / "heal_budget.json"


def _budget_left() -> bool:
    """True while today's repairs are under `heal_per_day`."""
    try:
        data = json.loads(_budget_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    today = datetime.now().date().isoformat()
    return data.get(today, 0) < get_settings().heal_per_day


def _count_use() -> None:
    today = datetime.now().date().isoformat()
    try:
        data = json.loads(_budget_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = {today: data.get(today, 0) + 1}  # only today's count is kept
    _budget_file().parent.mkdir(parents=True, exist_ok=True)
    _budget_file().write_text(json.dumps(data), encoding="utf-8")
