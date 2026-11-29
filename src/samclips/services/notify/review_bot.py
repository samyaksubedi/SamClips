"""
notify/review_bot.py — review clips from Telegram (PLAN 7b).

Every clip that lands in Review is also sent to the user's Telegram as a small preview video with
buttons:

    [✅ Approve] [❌ Reject]
    [🔁 Re-render]

Reject asks for a reason (one tap): weak moment / bad crop / captions / hook / duplicate.
The message is then edited to show the result ("✅ Approved"), so the chat doubles as a log.

Two halves:
    send_preview(clip_id)   called by the worker right after a clip renders (in a background thread,
                            so a slow upload never holds up rendering)
    run_bot()               long-polls Telegram for button presses; runs inside `samclips api`
                            (or alone: `samclips telegram bot`). Only the configured chat can act.
"""

import json
import logging
import threading
import time
from pathlib import Path

import httpx

from samclips import paths
from samclips.config import get_settings
from samclips.core import ffmpeg
from samclips.core.db import session_scope
from samclips.core.models import Clip, Moment, Source
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify

log = logging.getLogger(__name__)

_API = "https://api.telegram.org/bot{token}/{method}"

# One-tap reject reasons (code → text saved on the clip; Claude sees recent ones as "avoid similar")
REASONS = {
    "weak": "Weak moment",
    "crop": "Bad crop / layout",
    "caps": "Caption problems",
    "hook": "Bad hook / title",
    "dup": "Duplicate",
}

PREVIEW_HEIGHT = 854  # 480×854 preview: ~1–3 MB, uploads fast on a slow connection


# ---------------------------------------------------------------- sending previews


def send_preview_async(clip_id: int) -> None:
    """Send the preview in the background (the worker goes on rendering)."""
    if _enabled():
        threading.Thread(target=_safe_send, args=(clip_id,), daemon=True, name=f"tg-preview-{clip_id}").start()


def _safe_send(clip_id: int) -> None:
    try:
        send_preview(clip_id)
    except Exception:  # never let an alert crash anything
        log.warning("Telegram preview for clip #%d failed", clip_id, exc_info=True)
        # No preview → an auto-approved clip still gets its note (schedule + Undo) as plain text
        if _auto_approved_status(clip_id):
            from samclips.services.notify.telegram import notify

            notify(_auto_note(clip_id), buttons=_undo_buttons(clip_id)["inline_keyboard"])


def _auto_approved_status(clip_id: int) -> str | None:
    """'🤖 Auto-approved · YouTube Mon 4:14 PM · …' for an approved clip with scheduled posts, else None."""
    from sqlalchemy import select

    from samclips.core.models import Clip, Post
    from samclips.core.timefmt import day_clock

    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None or clip.status != "approved":
            return None
        posts = s.scalars(select(Post).where(Post.clip_id == clip_id, Post.status == "scheduled")).all()
        ordered = sorted(posts, key=lambda p: p.scheduled_at)
        when = " · ".join(f"{p.platform} {day_clock(p.scheduled_at)}" for p in ordered)
    return f"🤖 Auto-approved — posts {when}" if when else "🤖 Auto-approved"


def _auto_note(clip_id: int) -> str:
    """Plain-text fallback when the preview video can't be sent."""
    return f"🎬 <b>Clip #{clip_id}</b>\n{_auto_approved_status(clip_id) or ''}"


def _undo_buttons(clip_id: int) -> dict:
    """An auto-approved clip: Undo (back to review, nothing posts) · Re-render."""
    return {"inline_keyboard": [[{"text": "↩️ Undo (don't post)", "callback_data": f"ua:{clip_id}"}],
                                [{"text": "🔁 Re-render", "callback_data": f"rr:{clip_id}"}]]}  # fmt: skip


def send_preview(clip_id: int) -> None:
    """Upload a small preview of the clip with Approve / Reject / Re-render buttons."""
    info = _clip_info(clip_id)
    if info is None or not info["file"] or not Path(info["file"]).exists():
        return
    preview = _make_preview(Path(info["file"]), clip_id)
    settings = get_settings()
    auto = _auto_approved_status(clip_id)  # approved by itself (score ≥ the auto-approve setting)?
    caption = _caption(info, auto) if auto else _caption(info)
    keyboard = _undo_buttons(clip_id) if auto else _buttons(clip_id)
    with preview.open("rb") as fh:
        resp = httpx.post(
            _API.format(token=settings.telegram_bot_token, method="sendVideo"),
            data={
                "chat_id": settings.telegram_chat_id,
                "caption": caption,
                "parse_mode": "HTML",
                "supports_streaming": "true",
                "reply_markup": json.dumps(keyboard),
            },
            files={"video": (f"clip_{clip_id}.mp4", fh, "video/mp4")},
            timeout=180,
        )
    resp.raise_for_status()
    log.info("Telegram: preview of clip #%d sent", clip_id)


def _make_preview(clip: Path, clip_id: int) -> Path:
    """A 480p copy for the phone (the full 1080×1920 file can be 20+ MB)."""
    out = paths.tmp_dir() / f"tg_preview_{clip_id}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run_ffmpeg(
        [
            "-y",
            "-i",
            str(clip),
            "-vf",
            f"scale=-2:{PREVIEW_HEIGHT}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(out),
        ]  # fmt: skip
    )
    return out


def _clip_info(clip_id: int) -> dict | None:
    """What the caption needs, read in one DB session."""
    from samclips.services.pipeline import load_options

    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            return None
        m = s.get(Moment, clip.moment_id)
        src = s.get(Source, m.source_id)
        info = {
            "id": clip.id,
            "file": clip.file_path,
            "duration": clip.duration_sec or 0,
            "hook": m.hook,
            "title": m.title,
            "score": m.score,
            "picked_by": m.picked_by,
            "source": src.title or src.url,
            "source_id": src.id,
        }
    info["detector"] = load_options(info["source_id"]).get("detector")
    return info


def _caption(info: dict, status: str | None = None) -> str:
    """Caption under the preview (same layout as every other alert, see notify/messages.py)."""
    from samclips.services.notify import messages

    return messages.clip_caption(info, status)


def _buttons(clip_id: int) -> dict:
    """The main keyboard."""
    rows = [
        [
            {"text": "✅ Approve", "callback_data": f"a:{clip_id}"},
            {"text": "❌ Reject", "callback_data": f"r:{clip_id}"},
        ],
        [{"text": "🔁 Re-render", "callback_data": f"rr:{clip_id}"}],
    ]
    return {"inline_keyboard": rows}


def _channel_buttons(clip_id: int) -> dict:
    """'Post to which channel?' keyboard (shown after approving when there are several channels)."""
    from sqlalchemy import select

    from samclips.core.models import Channel

    with session_scope() as s:
        chans = s.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        rows = [[{"text": f"📤 {c.name}", "callback_data": f"ps:{clip_id}:{c.id}"}] for c in chans]
    rows.append([{"text": "Don't post", "callback_data": f"pn:{clip_id}"}])
    return {"inline_keyboard": rows}


def _reason_buttons(clip_id: int) -> dict:
    """The 'why reject?' keyboard."""
    rows = [[{"text": text, "callback_data": f"rj:{clip_id}:{code}"}] for code, text in REASONS.items()]
    rows.append([{"text": "↩ Back", "callback_data": f"b:{clip_id}"}])
    return {"inline_keyboard": rows}


# ---------------------------------------------------------------- receiving button presses


def run_bot(stop: threading.Event | None = None) -> None:
    """Long-poll Telegram for button presses until `stop` is set (runs forever by default)."""
    if not _enabled():
        log.info("Telegram review bot not started (no token/chat id)")
        return
    log.info("Telegram review bot listening")
    _set_menu()
    offset = _load_offset()
    while not (stop and stop.is_set()):
        try:
            # Button presses AND typed commands (/status, /review … — notify/commands.py)
            payload = {"offset": offset, "timeout": 25, "allowed_updates": ["callback_query", "message"]}
            updates = _call("getUpdates", payload, 35)
        except Exception as exc:  # network down → wait and retry
            log.debug("Telegram poll failed: %s", exc)
            time.sleep(10)
            continue
        for upd in updates.get("result", []):
            offset = upd["update_id"] + 1
            _save_offset(offset)
            try:
                if "callback_query" in upd:
                    handle_press(upd["callback_query"])
                elif "message" in upd:
                    handle_message(upd["message"])
            except Exception:
                log.exception("Telegram update handling failed")


def handle_message(msg: dict) -> None:
    """A typed message: answer commands (only from the configured chat — others are ignored)."""
    from samclips.services.notify import commands

    if str((msg.get("chat") or {}).get("id")) != str(get_settings().telegram_chat_id):
        return
    text = msg.get("text") or ""
    if not text.startswith("/") and "http" not in text.lower():
        return  # plain chat → nothing to do (a message with a link is clipped, see commands.answer)
    send_reply(msg["chat"]["id"], commands.answer(text))


def send_reply(chat_id: int | str, reply) -> None:  # noqa: ANN001 - commands.Reply
    """Send a command's answer: a picture board with the text as caption, else a text message."""
    from samclips.services.notify.telegram import notify_photo

    if reply.photo is not None:
        try:
            # notify_photo sends to the configured chat (the only one allowed to use the bot)
            if notify_photo(reply.photo, reply.text, buttons=reply.buttons):
                return
        finally:
            reply.photo.unlink(missing_ok=True)  # the board is a temp file
    body = {"chat_id": chat_id, "text": reply.text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply.buttons:
        body["reply_markup"] = {"inline_keyboard": reply.buttons}
    _call("sendMessage", body)


def _set_menu() -> None:
    """Fill Telegram's '/' command menu so the commands can be tapped instead of typed."""
    from samclips.services.notify import commands

    try:
        _call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands.MENU]})
    except Exception:  # cosmetic — the commands work without the menu
        log.debug("setMyCommands failed", exc_info=True)


def start_bot_thread() -> threading.Thread | None:
    """Start the bot next to the API server (daemon thread)."""
    if not _enabled():
        return None
    thread = threading.Thread(target=run_bot, daemon=True, name="telegram-review-bot")
    thread.start()
    return thread


def handle_press(cq: dict) -> None:
    """Apply one button press (only from the configured chat — anyone else is ignored)."""
    settings = get_settings()
    chat_id = str(((cq.get("message") or {}).get("chat") or {}).get("id"))
    if chat_id != str(settings.telegram_chat_id):
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Not allowed"})
        return
    msg = cq["message"]
    parts = (cq.get("data") or "").split(":")
    # /help buttons: "cmd:<name>" → run that command and send its answer as a new message
    if parts[0] == "cmd":
        from samclips.services.notify import commands

        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": f"/{parts[1]}"})
        send_reply(msg["chat"]["id"], commands.answer(f"/{parts[1]}"))
        return
    # /settings buttons: "st:…" → change the setting, redraw the same message
    if parts[0] == "st":
        from samclips.services.notify import settings_bot

        (text, rows), toast = settings_bot.press(cq.get("data") or "")
        body = {
            "chat_id": msg["chat"]["id"],
            "message_id": msg["message_id"],
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": {"inline_keyboard": rows},
        }
        try:
            _call("editMessageText", body)
        except httpx.HTTPStatusError:
            pass  # "message is not modified" (same screen tapped twice) — nothing to do
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # /discover sort buttons ("cs:new") → the board again, sorted that way (a new picture message)
    if parts[0] == "cs":
        from samclips.services.notify import commands

        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Sorting…"})
        send_reply(msg["chat"]["id"], commands.cmd_discover(parts[1] if len(parts) > 1 else "score"))
        return
    # /alerts buttons + a live alert's "🔕 No more alerts" ("wt:<slug>:<1|0>") → switch it
    if parts[0] == "wt" and len(parts) >= 3:
        from samclips.services.live import campaign_watch
        from samclips.services.notify import commands

        on = parts[2] == "1"
        campaign_watch.set_alerts(parts[1], on)
        chat, mid = msg["chat"]["id"], msg["message_id"]
        if "Live alerts" in (msg.get("text") or ""):  # the /alerts screen → redraw it in place
            text, rows = commands.alerts_screen()
            body = {"chat_id": chat, "message_id": mid, "text": text, "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": rows}}  # fmt: skip
            try:
                _call("editMessageText", body)
            except httpx.HTTPStatusError:
                pass  # "message is not modified"
        else:  # a live alert → drop just that button row
            keyboard = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
            kept = [row for row in keyboard if not any(b.get("callback_data", "").startswith("wt:") for b in row)]
            _call("editMessageReplyMarkup", {"chat_id": chat, "message_id": mid,
                                             "reply_markup": {"inline_keyboard": kept}})  # fmt: skip
        toast = "🔔 Alerts on" if on else "🔕 Alerts off (/alerts to turn back on)"
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # New upload alert (A2): [🎬 Clip it] / [Skip] ("ul:<key>" / "ux:<key>")
    if parts[0] in ("ul", "ux") and len(parts) >= 2:
        from samclips.services import automation

        toast = automation.press(parts[0], parts[1])
        _call("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                         "reply_markup": {"inline_keyboard": []}})  # fmt: skip
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # Joined-campaign live alert: [🔴 Record] / [Skip] ("lw:twitch:kaicenat" / "lx:…")
    if parts[0] in ("lw", "lx"):
        from samclips.services.live import campaign_watch

        data = (cq.get("data") or "")[3:]
        toast = campaign_watch.record(data) if parts[0] == "lw" else campaign_watch.skip(data)
        _call("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                         "reply_markup": {"inline_keyboard": []}})  # fmt: skip
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # Discovery alert: record a live YouTube channel (its id isn't a number → handled first)
    if parts[0] == "lr":
        from samclips.services.live import discover

        discover.record(parts[1])
        _call("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                         "reply_markup": {"inline_keyboard": []}})  # fmt: skip
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Added — recording starts within ~3 min"})
        return
    action, clip_id = parts[0], int(parts[1])
    # Campaign buttons (Campaign Scout alerts): read rules / join → worker jobs (hub browser)
    if action in ("cb", "cj", "cc"):
        from samclips.core.jobs import enqueue

        if action == "cc":
            # Make clips: find + queue the footage right away (seconds), the "queued" message follows now
            from samclips.services.scout import brief

            brief.make_clips_soon(clip_id)
        else:
            job = {"cb": "campaign_brief", "cj": "campaign_join"}[action]
            enqueue(job, {"campaign_id": clip_id}, priority=15)
        if action == "cj":  # one tap is enough: remove THAT Join button so it isn't joined twice
            # (a /campaigns board has buttons for 5 campaigns — the others stay)
            keyboard = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
            _call(
                "editMessageReplyMarkup",
                {
                    "chat_id": msg["chat"]["id"],
                    "message_id": msg["message_id"],
                    "reply_markup": {"inline_keyboard": without_button(keyboard, cq.get("data") or "")},
                },
            )
        toast = {
            "cb": "Reading the rules… (1–2 min)",
            "cj": "Joining… the rules come next",
            "cc": "Finding the footage… a message follows",
        }[action]
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # 🚪 Leave a joined campaign: cx = ask first, cy = yes → job, cn = keep it (id = the campaign)
    if action in ("cx", "cy", "cn"):
        cid = clip_id
        if action == "cx":
            rows = [[{"text": "⚠️ Yes, leave this campaign", "callback_data": f"cy:{cid}"}],
                    [{"text": "Keep it", "callback_data": f"cn:{cid}"}]]  # fmt: skip
            _edit(msg, None, {"inline_keyboard": rows})
            toast = "Leaves it on the site, cancels its scheduled posts — confirm below"
        elif action == "cy":
            from samclips.core.jobs import enqueue

            enqueue("campaign_leave", {"campaign_id": cid}, priority=16, max_attempts=1)
            _edit(msg, None, None)
            toast = "Leaving the campaign…"
        else:
            keep = [[{"text": "🎬 Make clips", "callback_data": f"cc:{cid}"},
                     {"text": "🚪 Leave", "callback_data": f"cx:{cid}"}]]  # fmt: skip
            _edit(msg, None, {"inline_keyboard": keep})
            toast = "Kept"
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    # 🗑 Delete everywhere (non-campaign clips): dx = ask first, dy = yes → job, dn = never mind
    if action in ("dx", "dy", "dn"):
        from samclips.services.posting import deleter

        if action == "dx":
            if deleter.campaign_linked(clip_id):
                toast = "Campaign clips can't be deleted here (they were submitted)"
            else:
                rows = [[{"text": f"⚠️ Yes, delete clip #{clip_id} everywhere", "callback_data": f"dy:{clip_id}"}],
                        [{"text": "Cancel", "callback_data": f"dn:{clip_id}"}]]  # fmt: skip
                _edit(msg, None, {"inline_keyboard": rows})
                toast = "Deleting is permanent — confirm below"
        elif action == "dy":
            from samclips.core.jobs import enqueue

            enqueue("delete_clip_everywhere", {"clip_id": clip_id}, priority=17, max_attempts=1)
            _edit(msg, None, None)
            toast = "Deleting from YouTube, Instagram, TikTok…"
        else:
            _edit(msg, None, {"inline_keyboard": [[{"text": "🗑 Delete everywhere", "callback_data": f"dx:{clip_id}"}]]})
            toast = "Kept"
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})
        return
    info = _clip_info(clip_id)
    if info is None:
        _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Clip not found"})
        return

    if action == "a":
        set_clip_status(clip_id, "approved")
        # Approved → schedule on the channel (one channel) or ask which channel (several)
        from samclips.services.posting import scheduler

        posts = scheduler.on_approved(clip_id)
        if posts is None:
            _edit(msg, _caption(info, "✅ Approved — post it to which channel?"), _channel_buttons(clip_id))
        else:
            _edit(msg, _caption(info, "✅ Approved" + (" · scheduled ↓" if posts else "")), None)
            if posts:
                notify(messages.scheduled(clip_id, posts))
        toast = "Approved"
    elif action == "ps":  # channel picked after approving
        from samclips.services.posting import scheduler

        posts = scheduler.schedule_clip(clip_id, int(parts[2]))
        _edit(msg, _caption(info, "✅ Approved · scheduled ↓"), None)
        notify(messages.scheduled(clip_id, posts))
        toast = "Scheduled"
    elif action == "pn":  # approved, but don't post
        _edit(msg, _caption(info, "✅ Approved · not posted"), None)
        toast = "OK, not posting it"
    elif action == "r":
        _edit(msg, None, _reason_buttons(clip_id))  # ask why
        toast = "Why reject?"
    elif action == "ua":  # undo an auto-approve: nothing goes out, back to review
        from samclips.services.posting import scheduler

        n = scheduler.cancel_clip_posts(clip_id)
        set_clip_status(clip_id, "pending_review")
        if msg.get("video"):  # the preview itself → back to a normal review card
            _edit(msg, _caption(info, f"↩️ Auto-approve undone — {n} post(s) cancelled"), _buttons(clip_id))
        else:  # an older plain-text "Auto-approved" note
            note = (f"↩️ Clip #{clip_id}: auto-approve undone — {n} post(s) cancelled, "
                    "back in review (use its preview to approve or reject).")  # fmt: skip
            _call("editMessageText",
                  {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"], "parse_mode": "HTML", "text": note})
        toast = "Undone"
    elif action == "rj":
        from samclips.services.posting import scheduler

        reason = REASONS.get(parts[2], "Rejected")
        set_clip_status(clip_id, "rejected", reason)
        scheduler.cancel_clip_posts(clip_id)  # an auto-approved clip rejected later never goes out
        _edit(msg, _caption(info, f"❌ Rejected — {reason}"), None)
        toast = "Rejected"
    elif action == "b":
        _edit(msg, None, _buttons(clip_id))
        toast = ""
    elif action == "rr":
        from samclips.core.jobs import enqueue

        enqueue("rerender_clip", {"clip_id": clip_id}, priority=20)
        _edit(msg, _caption(info, "🔁 Re-rendering… a new preview will arrive"), None)
        toast = "Re-render queued"
    else:
        toast = "Unknown button"
    _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": toast})


def without_button(keyboard: list, callback_data: str) -> list:
    """The keyboard minus the button with this callback_data (rows left empty are dropped)."""
    rows = [[b for b in row if b.get("callback_data") != callback_data] for row in keyboard]
    return [row for row in rows if row]


def set_clip_status(clip_id: int, status: str, reason: str | None = None) -> None:
    """Same effect as the dashboard's Approve / Reject buttons."""
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is not None:
            clip.status, clip.reject_reason = status, reason


# ---------------------------------------------------------------- small helpers


def _enabled() -> bool:
    settings = get_settings()
    return bool(settings.telegram_bot_token and settings.telegram_chat_id and settings.telegram_clip_previews)


def _call(method: str, payload: dict, timeout: float = 20) -> dict:
    resp = httpx.post(
        _API.format(token=get_settings().telegram_bot_token, method=method), json=payload, timeout=timeout
    )
    resp.raise_for_status()
    return resp.json()


def _edit(msg: dict, caption: str | None, keyboard: dict | None) -> None:
    """Change the preview's caption and/or buttons (keyboard None = remove buttons)."""
    base = {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"]}
    if caption is not None:
        _call(
            "editMessageCaption",
            {**base, "caption": caption, "parse_mode": "HTML", "reply_markup": keyboard or {"inline_keyboard": []}},
        )
    else:
        _call("editMessageReplyMarkup", {**base, "reply_markup": keyboard or {"inline_keyboard": []}})


def _offset_file() -> Path:
    return paths.data_dir() / "telegram_offset.json"


def _load_offset() -> int:
    try:
        return int(json.loads(_offset_file().read_text(encoding="utf-8"))["offset"])
    except (OSError, ValueError, KeyError):
        return 0


def _save_offset(offset: int) -> None:
    _offset_file().write_text(json.dumps({"offset": offset}), encoding="utf-8")
