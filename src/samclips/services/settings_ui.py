"""
services/settings_ui.py — the settings you can change from the dashboard and from Telegram.

One catalog (GROUPS) describes every editable setting: label, plain-words help, type, limits and
the quick choices Telegram shows. Both the dashboard's Settings page (api/routes/settings.py) and
Telegram's /settings (notify/settings_bot.py) read and write through here, so they always agree.

    groups_view()            every group with current values (secrets only as "set / not set")
    set_value(key, value)    check + save to .env → every process picks it up within ~a minute
    reset(key)               remove from .env → back to the default

Changes are saved to the project's .env and get_settings() re-reads .env when it changes, so the
worker, the live recorder and the API use the new value without a restart.

Not in here on purpose: paths, ports, Whisper model, Telegram token/chat id (changing those
needs a restart or would lock you out of the bot) — edit .env for those.
"""

from dataclasses import dataclass, field
from typing import Any

from pydantic import TypeAdapter, ValidationError

from samclips.config import Settings, get_settings, unset_env, write_env
from samclips.core.timefmt import hour_label


@dataclass(frozen=True)
class Item:
    """One editable setting."""

    key: str  # Settings field name (env var = SAMCLIPS_<KEY>)
    label: str
    help: str
    kind: str  # bool | int | float | choice | text | secret
    options: tuple = ()  # choice: allowed values
    labels: tuple = ()  # choice: how each value is shown ("Off" for -1 …); same order as options
    presets: tuple = ()  # int/float: quick values Telegram offers
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str = ""
    danger_on: Any = None  # changing TO this value asks "are you sure?" (e.g. dry run → off)
    danger_text: str = ""


@dataclass(frozen=True)
class Group:
    """A set of related settings (one card on the dashboard, one screen in Telegram)."""

    key: str
    title: str
    icon: str
    description: str
    items: tuple[Item, ...] = field(default_factory=tuple)


_HOURS = tuple(range(-1, 24))
# The 66 Studio caption styles, for the auto-clip caption style choice
from samclips.services.studio.caption_styles import all_styles as _all_styles  # noqa: E402

_CAPTION_STYLES = tuple(_all_styles())
_CAPTION_LABELS = tuple(v["name"] for v in _all_styles().values())
GROUPS: tuple[Group, ...] = (
    Group("posting", "Posting", "📤", "How approved clips go out", (
        Item("posting_dry_run", "Dry run", "Fill everything in, stop before Share/Publish and send a screenshot. "
             "Turn OFF to really post.", "bool", danger_on=False,
             danger_text="Turn real posting ON? Approved clips will be published on your accounts."),
        Item("auto_approve_score", "Auto-approve from score", "Clips Claude scores at least this high are approved "
             "and scheduled by themselves (you still get the preview, with Undo). Lower ones wait for you.", "choice",
             options=(0, 85, 90, 95), labels=("Off", "85+", "90+", "95+")),
        Item("youtube_upload_via", "YouTube uploads via", "Browser = YouTube Studio like a person (dry run shows a "
             "screenshot). API = official upload (needs `samclips youtube connect`).", "choice",
             options=("browser", "api"), labels=("Browser (YouTube Studio)", "Official API")),
        Item("upload_alerts_min", "New upload alerts", "Check watched creators' channels for new long videos "
             "(Telegram 📺 with Clip it).", "choice", options=(0.0, 30.0, 45.0, 60.0, 120.0),
             labels=("Off", "30 min", "45 min", "1 hour", "2 hours")),
        Item("weekly_report", "Weekly report", "Views, posts, best clip, best campaign and earnings once a week "
             "on Telegram.", "bool"),
        Item("auto_update_ytdlp", "Update yt-dlp weekly", "Keeps downloads working when YouTube changes.", "bool"),
        Item("heal_per_day", "Self-repairs per day", "How many times a day Claude may repair a script after a "
             "site changed its buttons.", "int", presets=(0, 3, 6, 10), min=0, max=30),
    )),
    Group("telegram", "Telegram", "💬", "What the bot sends you", (
        Item("telegram_clip_previews", "Clip previews", "Every new clip arrives as a video with Approve / Reject "
             "buttons. (Also keeps the command bot running.)", "bool"),
        Item("daily_summary_hour", "Daily summary", "When the day's summary arrives (your local time).", "choice",
             options=_HOURS, labels=("Off",) + tuple(hour_label(h) for h in range(24))),
    )),
    Group("scout", "Campaign Scout", "🎯", "Finding campaigns on the clipping sites", (
        Item("scout_every_hours", "Scan every", "How often the clipping sites are checked for campaigns.", "choice",
             options=(0.0, 0.5, 1.0, 2.0, 3.0, 6.0), labels=("Off", "30 min", "1 hour", "2 hours", "3 hours",
                                                              "6 hours")),
        Item("scout_alert_min_score", "Alert from score", "New campaigns scoring at least this (0–100) are sent to "
             "Telegram.", "int", presets=(50, 60, 70, 80), min=0, max=100, step=5),
        Item("scout_niches", "Your niches", "Words that make a campaign fit you (comma-separated).", "text"),
        Item("scout_exclude", "Always hide", "Campaigns with these words are never shown (comma-separated).", "text"),
    )),
    Group("live", "Live recorder", "🔴", "Recording streams and clipping them live", (
        Item("live_sweep_min", "Claude sweep", "Every N minutes the newest N minutes are transcribed and Claude "
             "looks for moments (~6 Claude calls/hour/stream at 10).", "choice",
             options=(0, 5, 10, 15, 20, 30), labels=("Off", "5 min", "10 min", "15 min", "20 min", "30 min")),
        Item("live_audio_spikes", "Audio spikes", "Clip loud screaming / laughing (free, no Claude).", "bool"),
        Item("live_max_clips_per_hour", "Max clips per hour", "Per stream, so one hype stream can't flood you.",
             "int", presets=(4, 8, 12, 20), min=1, max=60),
        Item("live_spike_min_score", "Chat spike strength", "Weaker chat spikes than this are ignored "
             "(higher = fewer, stronger clips).", "float", presets=(8.0, 12.0, 16.0, 20.0), min=1, max=100),
        Item("live_max_parallel", "Streams at once", "How many streams can record at the same time.", "int",
             presets=(1, 2, 3, 4), min=1, max=6),
        Item("live_max_height", "Recording quality", "Lower = smaller files.", "choice", options=(720, 1080),
             labels=("720p", "1080p")),
        Item("live_check_every_sec", "Check channels every", "How often each watchlist channel is checked for "
             "'is it live?'.", "choice", options=(60, 120, 180, 300, 600),
             labels=("1 min", "2 min", "3 min", "5 min", "10 min")),
        Item("live_keep_recordings", "Keep full recordings", "Keep whole streams for `live to-source` "
             "(~4.7 GB per hour at 1080p). Off = only the last 30 min.", "bool"),
        Item("live_min_free_gb", "Min free disk", "Don't start recording below this much free space.", "int",
             presets=(20, 50, 100), min=5, max=1000, unit="GB"),
        Item("campaign_watch_sec", "Joined-campaign alerts", "When a creator of a campaign you joined goes live: "
             "Telegram with a Record button. How often to check.", "choice", options=(0, 60, 120, 180, 300),
             labels=("Off", "1 min", "2 min", "3 min", "5 min")),
        Item("live_discover_min", "Discovery", "Search YouTube for live streams of campaign creators every N min.",
             "choice", options=(0, 15, 30, 60), labels=("Off", "15 min", "30 min", "1 hour")),
        Item("live_discover_query", "Discovery search", "What discovery searches for.", "text"),
    )),
    Group("clips", "Clip making", "🎬", "How many clips and how Claude picks them", (
        Item("clips_every_min", "One clip per", "Without a typed number: one clip per N minutes of video.", "float",
             presets=(3.0, 6.0, 10.0), min=1, max=60, unit="min"),
        Item("clips_max", "Max clips per video", "Upper limit per video.", "int", presets=(10, 25, 40), min=1,
             max=100),
        Item("min_clip_score", "Min clip score", "Moments scored lower (0–100) are never rendered.", "int",
             presets=(55, 65, 75), min=0, max=100, step=5),
        Item("compilation_every", "Best-moments compilation", "Every N-th video also gets one clip that joins "
             "2–3 strong moments that weren't rendered (goes to Review).", "choice", options=(0, 3, 5, 10),
             labels=("Off", "Every 3rd video", "Every 5th video", "Every 10th video")),
        Item("clip_min_sec", "Shortest clip", "Seconds.", "float", presets=(10.0, 15.0, 20.0), min=5, max=120,
             unit="s"),
        Item("clip_max_sec", "Longest clip", "Seconds.", "float", presets=(45.0, 60.0, 90.0), min=10, max=180,
             unit="s"),
        Item("ai_provider", "AI provider", "Use Claude Code or Codex for campaigns, moments, and other AI tasks.",
             "choice", options=("claude", "codex"), labels=("Claude Code", "Codex")),
        Item("codex_fallback", "Codex backup", "Claude hits its 5-hour or weekly limit → Codex takes over "
             "(even mid-job) until Claude is back.", "bool"),
        Item("codex_model", "Codex model", "Empty uses the model in your Codex config.", "text"),
        Item("codex_judge_model", "Codex judge model", "Empty uses the Codex model above.", "text"),
        Item("claude_model", "Claude model", "Finds the moments when Claude Code is selected.", "choice",
             options=("haiku", "sonnet", "opus"), labels=("Haiku", "Sonnet", "Opus")),
        Item("claude_judge_model", "Judge model", "Ranks all candidates of a video together.", "choice",
             options=("haiku", "sonnet", "opus"), labels=("Haiku", "Sonnet", "Opus")),
        Item("gemini_ask", "Gemini Ask on YouTube videos", "On for every YouTube video: YouTube's Gemini 'Ask' "
             "adds its moments to Claude's, the judge picks the best. Turn off only if Ask misbehaves.", "bool"),
        Item("gemini_ask_per_day", "Gemini per day", "Daily limit (keeps the Google account safe).", "int",
             presets=(10, 25, 40), min=0, max=60),
    )),
    Group("captions", "Captions", "💬", "How captions are timed and who is captioned", (
        Item("precise_word_timing", "Precise word timing", "Re-time every word on the voice (GPU, ~+3 s per clip).",
             "bool"),
        Item("caption_speakers", "Who gets captions", "Streamer only leaves out game characters / other people "
             "(needs the Hugging Face token below + `uv sync --extra speakers`).", "choice",
             options=("all", "streamer_only"), labels=("Everyone", "Streamer only")),
        Item("auto_caption_style", "Auto-clip caption style", "Use one of Studio's 66 caption styles on every "
             "automatic clip (Classic = the clipper's own captions).", "choice",
             options=("classic", *_CAPTION_STYLES), labels=("Classic", *_CAPTION_LABELS)),
        Item("auto_studio_preset", "Auto-clip Studio preset", "Name of a saved Studio preset: its hook look, "
             "watermark and emoji go on every automatic clip (empty = off).", "text"),
        Item("auto_look_rotation", "Look rotation", "Several looks taken in turn so no two clips in a row look "
             "the same: saved Studio preset names or caption style keys, comma-separated (empty = off). Looks "
             "that do well for a creator are picked more often.", "text"),
    )),
    Group("downloads", "Downloads", "⬇️", "Video quality and disk use", (
        Item("download_max_height", "Max quality", "Higher keeps small facecams sharp.", "choice",
             options=(720, 1080, 1440, 2160), labels=("720p", "1080p", "1440p", "4K")),
        Item("long_vod_minutes", "Long video from", "YouTube videos at least this long get the lower quality "
             "below (0 = never).", "int", presets=(0, 60, 120), min=0, max=1440, unit="min"),
        Item("long_vod_max_height", "Long video quality", "Max quality for long YouTube videos.", "choice",
             options=(720, 1080, 1440), labels=("720p", "1080p", "1440p")),
        Item("source_keep_days", "Free finished videos after", "A video whose clips are all done (posted / "
             "rejected / expired) loses its file after this many days. Transcript + moments stay.", "choice",
             options=(0.0, 1.0, 3.0, 7.0, 14.0), labels=("Never", "1 day", "3 days", "7 days", "14 days")),
        Item("studio_proxy_keep_days", "Studio preview copies", "Delete the light preview copy of Studio projects "
             "not opened for this long (made again on demand).", "choice", options=(0.0, 7.0, 14.0, 30.0),
             labels=("Keep", "7 days", "14 days", "30 days")),
        Item("worker_mode", "Worker", "Lanes = clipping, posting and background work run side by side (a long "
             "render never delays a post); restarted by themselves if one crashes. Restart the app after "
             "changing.", "choice", options=("lanes", "single"), labels=("3 lanes", "One process")),
        Item("whisper_idle_unload_min", "Free Whisper when idle", "Unload the speech model after this many idle "
             "minutes (gives ~3 GB of graphics memory back).", "choice", options=(0.0, 2.0, 5.0, 15.0),
             labels=("Never", "2 min", "5 min", "15 min")),
    )),
    Group("desktop", "Desktop app", "🖥️", "The SamClips window, tray icon and Windows start-up", (
        Item("start_with_windows", "Start with Windows", "Open SamClips in the tray when you log in, so clips "
             "and posts carry on without you opening it.", "bool"),
        Item("close_to_tray", "Keep running when closed", "Closing the window hides SamClips to the tray (the "
             "icon by the clock) and work goes on. OFF = closing the window quits SamClips.", "bool"),
        Item("app_zoom", "App size", "Size of text and everything in the window. Auto undoes Windows display "
             "scaling (125 % → 80 %). Ctrl + mouse wheel zooms for a moment too.", "choice",
             options=(0.0, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25), labels=("Auto", "70%", "80%", "90%", "100%", "110%",
                                                                   "125%")),
    )),
    Group("keys", "Keys", "🔑", "Optional accounts (saved privately in .env — never shown again)", (
        Item("hf_token", "Hugging Face token", "For 'Streamer only' captions. huggingface.co/settings/tokens "
             "(Read token).", "secret"),
        Item("twitch_client_id", "Twitch client ID", "dev.twitch.tv/console/apps — official live checks.",
             "secret"),
        Item("twitch_client_secret", "Twitch client secret", "From the same Twitch app.", "secret"),
        Item("kick_client_id", "Kick client ID", "kick.com/settings/developer — official live checks.", "secret"),
        Item("kick_client_secret", "Kick client secret", "From the same Kick app.", "secret"),
    )),
)  # fmt: skip

BY_KEY: dict[str, Item] = {it.key: it for g in GROUPS for it in g.items}
GROUP_OF: dict[str, Group] = {it.key: g for g in GROUPS for it in g.items}


class SettingError(ValueError):
    """The value isn't allowed for this setting (message says why, in plain words)."""


# ---------------------------------------------------------------- reading


def default_of(key: str) -> Any:
    """The default written in config.Settings."""
    return Settings.model_fields[key].default


def current(key: str) -> Any:
    """The value in use right now ("Start with Windows" = whether the Startup entry really exists)."""
    if key == "start_with_windows":
        from samclips import desktop

        return desktop.autostart_enabled()
    return getattr(get_settings(), key)


def _apply(key: str, value: Any) -> None:
    """Settings that change something outside .env: do that too."""
    if key == "start_with_windows":
        from samclips import desktop

        desktop.set_autostart(bool(value))


def show(item: Item, value: Any) -> str:
    """How a value is shown to a person: 'ON', '1080p', '21:00', '10 min', '6', 'set'."""
    if item.kind == "secret":
        return "set" if value else "not set"
    if item.kind == "bool":
        return "ON" if value else "OFF"
    if item.kind == "choice":
        for opt, lab in zip(item.options, item.labels, strict=False):
            if _same(opt, value):
                return lab
        return str(value)
    if item.kind in ("int", "float"):
        num = f"{value:g}" if isinstance(value, float) else str(value)
        return f"{num} {item.unit}".strip()
    return str(value or "—")


def item_view(item: Item) -> dict:
    """One setting as JSON for the dashboard (secrets: only whether one is set)."""
    value = current(item.key)
    secret = item.kind == "secret"
    return {
        "key": item.key,
        "label": item.label,
        "help": item.help,
        "kind": item.kind,
        "value": None if secret else value,
        "display": show(item, value),
        "default": None if secret else default_of(item.key),
        "changed": bool(value) if secret else not _same(value, default_of(item.key)),
        "options": [{"value": o, "label": lab} for o, lab in zip(item.options, item.labels, strict=False)],
        "min": item.min,
        "max": item.max,
        "step": item.step,
        "unit": item.unit,
        "danger_on": item.danger_on,
        "danger_text": item.danger_text,
    }


def groups_view() -> list[dict]:
    """Every group with its settings (dashboard Settings page)."""
    return [
        {
            "key": g.key,
            "title": g.title,
            "icon": g.icon,
            "description": g.description,
            "items": [item_view(it) for it in g.items],
        }  # fmt: skip
        for g in GROUPS
    ]


# ---------------------------------------------------------------- writing


def _same(a: Any, b: Any) -> bool:
    """Equal, treating 1 and 1.0 alike (but never True as 1)."""
    numbers = (int, float)
    if isinstance(a, numbers) and isinstance(b, numbers) and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return a == b


def check(key: str, value: Any) -> Any:
    """The value converted to the setting's type, or SettingError explaining what's wrong."""
    item = BY_KEY.get(key)
    if item is None:
        raise SettingError(f"'{key}' can't be changed here")
    if item.kind == "secret":
        value = str(value or "").strip()
        if any(c.isspace() for c in value):
            raise SettingError("A key has no spaces — paste it again")
        return value
    if item.kind == "text":
        value = str(value or "").strip()
        if "\n" in value:
            raise SettingError("One line only")
        return value
    # Convert with the same type rules the app uses (pydantic): "true" → True, "10" → 10 …
    try:
        value = TypeAdapter(Settings.model_fields[key].annotation).validate_python(value)
    except ValidationError as exc:
        raise SettingError(f"Not a valid {item.kind}: {value!r}") from exc
    if item.kind == "choice" and not any(_same(value, o) for o in item.options):
        raise SettingError(f"Pick one of: {', '.join(item.labels)}")
    if item.kind in ("int", "float"):
        if item.min is not None and value < item.min:
            raise SettingError(f"At least {item.min:g}{item.unit and ' ' + item.unit}")
        if item.max is not None and value > item.max:
            raise SettingError(f"At most {item.max:g}{item.unit and ' ' + item.unit}")
    return value


def _env_text(value: Any) -> str:
    """How a value is written in .env (true/false, 10, 0.5, text)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def set_value(key: str, value: Any) -> Any:
    """Check and save a setting; returns the saved value. Empty secret = remove it."""
    value = check(key, value)
    name = f"SAMCLIPS_{key.upper()}"
    if BY_KEY[key].kind == "secret" and not value:
        unset_env(name)
    else:
        write_env(name, _env_text(value))
    _apply(key, value)
    return current(key)


def reset(key: str) -> Any:
    """Back to the default (the line is removed from .env)."""
    if key not in BY_KEY:
        raise SettingError(f"'{key}' can't be changed here")
    unset_env(f"SAMCLIPS_{key.upper()}")
    _apply(key, default_of(key))
    return current(key)
