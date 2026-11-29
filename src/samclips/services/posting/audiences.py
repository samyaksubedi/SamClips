"""
posting/audiences.py — WHEN to post, in the time zones of the audience we want (PLAN Phase 6c).

A channel picks an audience preset. Each preset = posting windows in the viewers' OWN local time
(the scheduler converts them; daylight saving handled by the tz database).

Research (2026, viewers' local time): Buffer (7.1M TikTok posts, 1.8M YouTube videos), Sprout Social,
SocialPilot, posttiming.co —
  * evenings ~6–11 pm are the strongest window on TikTok / Shorts / Reels
  * second windows: morning scroll ~7–10 am and lunch ~12–2 pm
  * UK evening (6–11 pm UK) = 1–6 pm US Eastern → fills the US afternoon
  * Australia evening 6–10 pm Sydney; YouTube Shorts peak Friday evening, TikTok on weekends

Tier 1 = US + UK + Canada + Australia; the US is by far the biggest, so it gets the most windows
(US Eastern windows also cover Canada's east; 6–11 pm ET = 3–8 pm Pacific).
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# (time zone, start hour, end hour) — end may be 24 (midnight)
Window = tuple[str, int, int]

ET, UK, AU = "America/New_York", "Europe/London", "Australia/Sydney"

PRESETS: dict[str, dict] = {
    "tier1": {
        "label": "Tier 1 (US · UK · CA · AU)",
        "windows": [(ET, 7, 10), (ET, 12, 14), (ET, 18, 23), (UK, 18, 23), (AU, 18, 22)],
    },
    "us": {"label": "United States (+ Canada)", "windows": [(ET, 7, 10), (ET, 12, 14), (ET, 18, 23)]},
    "uk": {"label": "United Kingdom", "windows": [(UK, 7, 9), (UK, 12, 14), (UK, 18, 23)]},
    "au": {"label": "Australia", "windows": [(AU, 7, 9), (AU, 12, 14), (AU, 18, 22)]},
    "local": {"label": "My own hours (laptop time)", "windows": []},  # uses the channel's window_start/end
    # "always" (around the clock) was removed 2026-11-29: posting day and night, every 10 min, got the
    # Instagram account banned and TikTok shadow-banned. A channel still set to it falls back to DEFAULT.
}
DEFAULT = "tier1"


def windows_for(audience: str | None, local_start: int = 10, local_end: int = 23) -> list[Window]:
    """The posting windows of a preset ('local' → the channel's own hours in the laptop's time zone)."""
    preset = PRESETS.get(audience or DEFAULT, PRESETS[DEFAULT])
    return preset["windows"] or [("local", local_start, local_end)]


def _zone(tz: str):  # noqa: ANN202 - tzinfo
    """'local' = the laptop's time zone, else an IANA zone like America/New_York."""
    return datetime.now().astimezone().tzinfo if tz == "local" else ZoneInfo(tz)


def in_window(t: datetime, windows: list[Window]) -> bool:
    """Is moment `t` (aware) inside any window, each judged in its own time zone?"""
    for tz, start, end in windows:
        local = t.astimezone(_zone(tz))
        hours = local.hour + local.minute / 60
        if start <= hours < end:
            return True
    return False


def day_key(t: datetime, windows: list[Window]) -> str:
    """Which 'posting day' a moment belongs to: the calendar day in the preset's MAIN time zone."""
    return t.astimezone(_zone(windows[0][0] if windows else "local")).date().isoformat()


def next_in_window(t: datetime, windows: list[Window], step_min: int = 10, max_days: int = 14) -> datetime | None:
    """The first moment ≥ t (in 10-minute steps) that is inside a window, or None within `max_days`."""
    end = t + timedelta(days=max_days)
    while t < end:
        if in_window(t, windows):
            return t
        t += timedelta(minutes=step_min)
    return None
