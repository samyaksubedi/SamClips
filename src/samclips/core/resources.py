"""
core/resources.py — RAM guard (PLAN 4.2b).

The laptop has 16 GB shared by Whisper, rendering, live recording, bot browsers AND the user's
own apps. So:
    * check_ram()      called regularly by the worker + live loop → Telegram alert when free RAM
                       is low (at most once per 30 min)
    * wait_for_ram()   heavy optional work (a bot browser) waits until enough RAM is free instead
                       of pushing the laptop into swapping / crashing
"""

import logging
import time

import psutil

from samclips.config import get_settings
from samclips.services.notify.telegram import notify

log = logging.getLogger(__name__)

ALERT_COOLDOWN_SEC = 30 * 60  # same alert at most every 30 minutes


def free_ram_gb() -> float:
    """RAM that programs can still use right now (GB)."""
    return psutil.virtual_memory().available / 1e9


def check_ram(where: str = "") -> float:
    """Alert (Telegram) if free RAM is below the alert level. Returns free GB."""
    free = free_ram_gb()
    limit = get_settings().low_ram_alert_gb
    if free < limit:
        total = psutil.virtual_memory().total / 1e9
        top = _top_processes()
        log.warning("Low RAM: %.1f GB free of %.0f GB (%s)", free, total, top)
        notify(
            f"⚠️ SamClips: low RAM — {free:.1f} GB free of {total:.0f} GB{f' ({where})' if where else ''}.\n"
            f"Biggest: {top}.\nClose some browser tabs/apps; optional jobs are waiting.",
            key="low_ram",
            cooldown_sec=ALERT_COOLDOWN_SEC,
        )
    return free


def wait_for_ram(min_gb: float, what: str, timeout_sec: float = 15 * 60) -> bool:
    """
    Wait (checking every minute) until `min_gb` RAM is free, up to `timeout_sec`.
    Returns False if it never got enough (the caller skips/postpones its work).
    """
    deadline = time.time() + timeout_sec
    while True:
        free = check_ram(what)
        if free >= min_gb:
            return True
        if time.time() > deadline:
            log.warning("%s skipped: only %.1f GB RAM free (needs %.1f)", what, free, min_gb)
            return False
        log.info("%s waiting for RAM: %.1f GB free, needs %.1f", what, free, min_gb)
        time.sleep(60)


def _top_processes(n: int = 3) -> str:
    """The `n` programs using the most RAM, summed per name (e.g. 'brave 4.1 GB, python 2.3 GB')."""
    usage: dict[str, float] = {}
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            name = (proc.info["name"] or "?").removesuffix(".exe").lower()
            usage[name] = usage.get(name, 0.0) + proc.info["memory_info"].rss / 1e9
        except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
            continue
    top = sorted(usage.items(), key=lambda x: x[1], reverse=True)[:n]
    return ", ".join(f"{name} {gb:.1f} GB" for name, gb in top)
