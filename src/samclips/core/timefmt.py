"""
core/timefmt.py — how times are SHOWN everywhere (Telegram, picture boards, CLI): 12-hour clock.

    clock(dt)        "1:05 PM"
    day_clock(dt)    "Sat 1:05 PM"
    hour_label(21)   "9 PM"     (0 → "12 AM", 12 → "12 PM")

Times are still stored and computed in 24-hour form (UTC in the database); only the text people
read changes. Naive datetimes from the database are UTC and are shown in the laptop's time zone.
(Windows' strftime has no "%-I", so the hour is built by hand.)
"""

from datetime import UTC, datetime


def _local(dt: datetime) -> datetime:
    """A database time (naive = UTC) or an aware time → the laptop's local time."""
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone()


def hour_label(hour: int) -> str:
    """21 → '9 PM', 0 → '12 AM', 12 → '12 PM'."""
    return f"{hour % 12 or 12} {'AM' if hour % 24 < 12 else 'PM'}"


def clock(dt: datetime, *, local: bool = True) -> str:
    """'1:05 PM' (local=False: show the time as given, no time-zone conversion)."""
    t = _local(dt) if local else dt
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def day_clock(dt: datetime, *, local: bool = True) -> str:
    """'Sat 1:05 PM'."""
    t = _local(dt) if local else dt
    return f"{t:%a} {clock(t, local=False)}"


def now_label() -> str:
    """'Sat 21 Nov · 1:05 PM' — the current local time (picture board headers)."""
    t = datetime.now().astimezone()
    return f"{t:%a %d %b} · {clock(t, local=False)}"
