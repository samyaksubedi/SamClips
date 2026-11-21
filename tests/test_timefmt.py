"""
tests/test_timefmt.py — every time people read is on the 12-hour clock (core/timefmt.py).
"""

from datetime import datetime

from samclips.core import timefmt
from samclips.services import settings_ui


def test_hour_labels() -> None:
    """Midnight / noon / evening read naturally."""
    assert [timefmt.hour_label(h) for h in (0, 9, 12, 13, 21, 23)] == [
        "12 AM",
        "9 AM",
        "12 PM",
        "1 PM",
        "9 PM",
        "11 PM",
    ]


def test_clock_and_day() -> None:
    """Minutes keep two digits; the weekday comes first."""
    t = datetime(2026, 11, 21, 13, 5)  # a Saturday
    assert timefmt.clock(t, local=False) == "1:05 PM"
    assert timefmt.clock(datetime(2026, 11, 21, 0, 30), local=False) == "12:30 AM"
    assert timefmt.day_clock(t, local=False) == "Sat 1:05 PM"


def test_settings_show_12_hour() -> None:
    """The daily-summary choices in Settings / Telegram use AM / PM."""
    item = settings_ui.BY_KEY["daily_summary_hour"]
    assert settings_ui.show(item, 21) == "9 PM" and settings_ui.show(item, -1) == "Off"
