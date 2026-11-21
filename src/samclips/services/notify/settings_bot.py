"""
notify/settings_bot.py — /settings in Telegram: change settings with buttons (services/settings_ui.py).

One message that updates in place as you tap (no chat spam):

    ⚙️ Settings                     📤 Posting                     🔴 Live · Claude sweep
    [📤 Posting] [💬 Telegram]  →   ✅ Dry run          (tap = flip) → [Off] [5 min] [✓ 10 min]
    [🎯 Scout]   [🔴 Live]          Self-repairs: 6 ›  (tap = pick)   [15 min] [20 min] [30 min]
    …                               [↩ All settings]                  [↺ Default] [↩ Back]

* switches flip with one tap; numbers / choices open a screen of quick values
* text settings and private keys are only changed on the dashboard (keys are never sent to chat)
* turning real posting ON asks "are you sure?" first
* changes are saved to .env → used everywhere within a minute, no restart

Callback data (Telegram allows 64 bytes): st:home · st:g:<group> · st:i:<key> · st:t:<key>
(flip) · st:v:<key>:<n> (pick value n) · st:y:<key> (confirmed) · st:r:<key> (reset)
"""

from samclips.services import settings_ui as ui
from samclips.services.notify.messages import esc

Screen = tuple[str, list]  # (Telegram HTML text, inline keyboard rows)

BACK_HOME = {"text": "↩ All settings", "callback_data": "st:home"}
DASHBOARD = "127.0.0.1:8000/settings"


def _values(item: ui.Item) -> list:
    """The quick values offered for a number / choice setting."""
    return list(item.options) if item.kind == "choice" else list(item.presets)


# ---------------------------------------------------------------- screens


def home() -> Screen:
    """Group buttons, 2 per row, plus the two settings people check most."""
    dry = ui.current("posting_dry_run")
    lines = [
        "⚙️ <b>Settings</b>",
        "Tap a group to see and change it. Changes apply within a minute — no restart.",
        f"🧪 Posting: <b>{'dry run (nothing is published)' if dry else 'LIVE — clips are really posted'}</b>",
        f"📊 Daily summary: <b>{ui.show(ui.BY_KEY['daily_summary_hour'], ui.current('daily_summary_hour'))}</b>",
    ]
    groups = [{"text": f"{g.icon} {g.title}", "callback_data": f"st:g:{g.key}"} for g in ui.GROUPS]
    rows = [groups[i : i + 2] for i in range(0, len(groups), 2)]
    return "\n\n".join(lines), rows


def group(key: str) -> Screen:
    """One group: every setting with its value + one-line help; a button per setting."""
    g = next((x for x in ui.GROUPS if x.key == key), None)
    if g is None:
        return home()
    blocks = [f"{g.icon} <b>{esc(g.title)}</b>\n<i>{esc(g.description)}</i>"]
    rows = []
    for it in g.items:
        value = ui.current(it.key)
        shown = ui.show(it, value)
        blocks.append(f"<b>{esc(it.label)}</b> — {esc(shown)}\n<i>{esc(it.help)}</i>")
        if it.kind == "bool":
            rows.append([{"text": f"{'✅' if value else '⬜'} {it.label}", "callback_data": f"st:t:{it.key}"}])
        elif it.kind in ("choice", "int", "float"):
            rows.append([{"text": f"{it.label}: {shown}  ›", "callback_data": f"st:i:{it.key}"}])
        # text + secret settings: dashboard only (shown above, no button)
    if any(it.kind in ("text", "secret") for it in g.items):
        blocks.append(f"<i>✏️ Text settings and keys: change them on the dashboard ({DASHBOARD}).</i>")
    rows.append([BACK_HOME])
    return "\n\n".join(blocks), rows


def item(key: str, note: str = "") -> Screen:
    """Quick values for one number / choice setting (3 per row, ✓ on the current one)."""
    it = ui.BY_KEY.get(key)
    if it is None:
        return home()
    value = ui.current(key)
    text = (
        f"{ui.GROUP_OF[key].icon} <b>{esc(it.label)}</b>\n<i>{esc(it.help)}</i>\n\n"
        f"Now: <b>{esc(ui.show(it, value))}</b>"
        f"{' (default)' if ui._same(value, ui.default_of(key)) else ''}"
    )
    if note:
        text += f"\n\n{note}"
    buttons = []
    for n, v in enumerate(_values(it)):
        label = ui.show(it, v)
        buttons.append({"text": f"✓ {label}" if ui._same(v, value) else label, "callback_data": f"st:v:{key}:{n}"})
    rows = [buttons[i : i + 3] for i in range(0, len(buttons), 3)]
    if not _values(it):
        text += f"\n\n<i>Change this one on the dashboard ({DASHBOARD}).</i>"
    rows.append(
        [
            {"text": f"↺ Default ({ui.show(it, ui.default_of(key))})", "callback_data": f"st:r:{key}"},
            {"text": "↩ Back", "callback_data": f"st:g:{ui.GROUP_OF[key].key}"},
        ]
    )
    return text, rows


def confirm(key: str) -> Screen:
    """'Are you sure?' before a risky change (real posting ON)."""
    it = ui.BY_KEY[key]
    return (
        f"⚠️ <b>{esc(it.danger_text)}</b>\n\n<i>You can switch it back here any time.</i>",
        [
            [{"text": "✅ Yes, do it", "callback_data": f"st:y:{key}"}],
            [{"text": "Cancel", "callback_data": f"st:g:{ui.GROUP_OF[key].key}"}],
        ],
    )


# ---------------------------------------------------------------- button presses


def press(data: str) -> tuple[Screen, str]:
    """Apply one settings button: (new screen for the same message, short toast)."""
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    key = parts[2] if len(parts) > 2 else ""
    try:
        if action == "home":
            return home(), ""
        if action == "g":
            return group(key), ""
        if action == "i":
            return item(key), ""
        it = ui.BY_KEY[key]
        if action == "t":  # flip a switch (risky direction → confirm first)
            new = not ui.current(key)
            if it.danger_on is not None and new == it.danger_on:
                return confirm(key), "Are you sure?"
            ui.set_value(key, new)
            return group(ui.GROUP_OF[key].key), f"{it.label}: {ui.show(it, new)}"
        if action == "y":  # confirmed risky change
            ui.set_value(key, it.danger_on)
            return group(ui.GROUP_OF[key].key), f"{it.label}: {ui.show(it, it.danger_on)}"
        if action == "v":  # picked a quick value
            value = _values(it)[int(parts[3])]
            if it.danger_on is not None and ui._same(value, it.danger_on):
                return confirm(key), "Are you sure?"
            ui.set_value(key, value)
            return item(key, note="✅ Saved — used within a minute."), f"{it.label}: {ui.show(it, value)}"
        if action == "r":
            value = ui.reset(key)
            return item(key, note="↺ Back to the default."), f"{it.label}: {ui.show(it, value)}"
    except (KeyError, IndexError, ValueError) as exc:  # stale button / bad value → back to the list
        return home(), f"Couldn't change that: {str(exc)[:80]}"
    return home(), ""
