"""
config.py — all app settings in one place.

Values come from (highest priority first):
    1. real environment variables (e.g. SAMCLIPS_CLAUDE_MODEL=opus)
    2. the `.env` file in the project root
    3. the defaults written below
"""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root = the folder that contains pyproject.toml (two levels above this file's package)
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed settings object. Every field can be overridden with SAMCLIPS_<FIELD_NAME>."""

    # --- Tell pydantic where to read .env from and which prefix to use ---
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_prefix="SAMCLIPS_",
        extra="ignore",
    )

    # --- Storage: heavy data lives outside the (OneDrive-synced) code folder ---
    data_dir: Path = Path(r"C:\SamClipsData")

    # --- Whisper speech-to-text ---
    whisper_model: str = "large-v3-turbo"
    whisper_device: str = "auto"  # auto | cuda | cpu
    whisper_compute_type: str = "int8_float16"  # used on GPU; CPU always uses int8
    # Unload Whisper after this many idle minutes (frees ~3 GB of the 6 GB VRAM); 0 = keep it loaded
    whisper_idle_unload_min: float = 5
    # Delete a finished video's file this many days after its last clip is done (posted / rejected /
    # expired) — the transcript + moments stay; 0 = keep every video
    source_keep_days: float = 3
    # Delete Studio's light preview copies of projects not opened for this many days (0 = keep)
    studio_proxy_keep_days: float = 14

    # --- AI provider (Claude remains the default) ---
    ai_provider: Literal["claude", "codex"] = "claude"
    claude_bin: str = "claude"
    claude_model: str = "sonnet"
    claude_timeout_sec: int = 600
    # Claude hits its 5-hour / weekly limit → the same call (and the next ones) go to Codex instead
    codex_fallback: bool = True
    claude_retry_min: int = 30  # while on Codex, try Claude again this often
    codex_bin: str = "codex"  # not on PATH → the Codex desktop app's bundled CLI is used
    codex_model: str = ""  # empty = the `model` in ~/.codex/config.toml (else the CLI default)
    codex_judge_model: str = ""  # empty = use codex_model for judge/post text
    codex_timeout_sec: int = 600

    # --- Clip Factory defaults ---
    # How many clips to render per video when you don't type a number:
    #   one per `clips_every_min` minutes of video, kept between clips_min and clips_max
    clips_every_min: float = 6.0
    clips_min: int = 2
    clips_max: int = 25
    # Moments Claude scores below this (0–100) are never rendered
    min_clip_score: int = 65
    # Model for the final "judge" round that ranks all candidates of a video together
    claude_judge_model: str = "opus"
    # Old fixed default (kept for compatibility; 0 = use the automatic rule above)
    clips_per_source: int = 0
    clip_min_sec: float = 15.0
    clip_max_sec: float = 60.0
    silence_max_gap: float = 0.45

    # --- Downloading: 1440p keeps small facecams sharper when they are enlarged ---
    download_max_height: int = 1440
    # Long YouTube VODs come in full (no part downloads) → cap them lower to save disk + time.
    # Videos at least `long_vod_minutes` long download at most `long_vod_max_height` (0 = no cap).
    long_vod_minutes: float = 60
    long_vod_max_height: int = 1080
    # Use a browser's YouTube login for the Viral Indexer when YouTube says "confirm you're not a bot".
    # Empty = off. Examples: "brave", "brave:Profile 2", "chrome". Uses that profile's cookies locally.
    ytdlp_cookies_browser: str | None = None

    # --- Live recorder (Phase 5) ---
    live_check_every_sec: int = 180  # how often each watchlist channel is checked for "is live?"
    live_max_parallel: int = 3  # streams recorded at the same time (bandwidth / disk / CPU)
    live_max_height: int = 1080  # recording quality (lower = smaller files)
    live_segment_sec: int = 600  # recordings are written in 10-minute pieces
    live_min_free_gb: float = 50.0  # stop starting new recordings below this much free disk
    live_spike_min_score: float = 12.0  # chat spikes weaker than this don't make a clip
    live_max_clips_per_hour: int = 8  # cap per stream so one hype stream can't flood the queue
    # Disk: 1080p60 Twitch ≈ 4.7 GB per stream-hour (measured). By default only a rolling buffer of the
    # last `live_buffer_min` minutes is kept while recording (spike clips are saved separately).
    # Set live_keep_recordings=true to keep everything for `samclips live to-source` (full-VOD processing).
    live_keep_recordings: bool = False
    live_buffer_min: int = 30
    # Multi-detector live (PLAN Phase 5b). Chat spikes alone miss moments chat doesn't react to:
    # audio spikes = sustained screaming/laughing vs the stream's last 10 min (no Claude cost);
    # sweep = every N minutes the newest N minutes go through the full Whisper + Claude flow
    # (≈ 6 Claude calls/hour/stream at 10; 0 = off; use 15 when recording 3 streams).
    live_audio_spikes: bool = True
    live_sweep_min: int = 10
    # Discovery: every N minutes search YouTube for live streams of this game and alert for creators
    # with an open campaign that we don't record yet (0 = off)
    # Creators of campaigns you JOINED: "is it live?" every N seconds → Telegram [Record] (0 = off)
    campaign_watch_sec: int = 120
    # YouTube uploads: "browser" = YouTube Studio in the channel bot browser (default, dry run = screenshot)
    # · "api" = official YouTube Data API (needs `samclips youtube connect`; Studio if the API fails)
    youtube_upload_via: str = "browser"
    live_discover_min: int = 30
    live_discover_query: str = "gta 6"
    # Official developer apps (live/official_api.py) — "is live?" via the platform's own API.
    # Twitch: dev.twitch.tv/console/apps · Kick: kick.com/settings/developer. Empty = yt-dlp only.
    twitch_client_id: str | None = None
    twitch_client_secret: str | None = None
    kick_client_id: str | None = None
    kick_client_secret: str | None = None

    # --- Telegram alerts (PLAN 7b). Token from @BotFather; chat id found by `samclips telegram setup` ---
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_clip_previews: bool = True  # each new clip → phone preview with Approve/Reject buttons
    daily_summary_hour: int = 21  # local hour for the daily Telegram summary (-1 = off)

    # --- RAM guard (PLAN 4.2b): alert when free RAM is low; browser jobs wait for enough RAM ---
    low_ram_alert_gb: float = 1.5  # Telegram alert below this much free RAM (at most every 30 min)
    browser_min_free_gb: float = 2.0  # a bot browser only opens with at least this much free RAM

    # --- Bot browsers (PLAN 4.2): one Brave data folder per account under <data_dir>/browser/ ---
    brave_path: Path = Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe")

    # --- YouTube "Ask" (Gemini) second opinion (PLAN: Idea — YouTube Ask) ---
    # Off until the `ask` bot browser is logged in (`samclips browser login ask`).
    gemini_ask: bool = True  # Ask on every YouTube video (not lives); off only as an emergency switch
    gemini_ask_per_day: int = 25

    # --- Posting (PLAN 6): true = fill everything in, stop before Share/Publish, screenshot to Telegram ---
    # Clips Claude scores at least this high are approved + scheduled by themselves (0 = off);
    # every clip still gets its Telegram preview. Campaign and non-campaign clips alike.
    auto_approve_score: int = 90
    posting_dry_run: bool = True  # low volume on purpose (logged-in account)
    # Self-healing browser scripts (browser/healing.py): Claude repairs per day when a site changed
    heal_per_day: int = 6

    # --- Campaign Scout (PLAN Phase 4): scans the logged-in `hub` bot browser's clipping sites ---
    scout_every_hours: float = 1.0  # automatic scan interval (0 = only when run by hand)
    # What we clip: campaigns mentioning these rank higher (comma-separated, lower-case)
    scout_niches: str = "gta,gta 6,gta vi,ishowspeed,speed,kai cenat,streamer,twitch,kick,gaming,mrbeast"
    # Never shown/alerted (comma-separated words in title/brand)
    scout_exclude: str = "casino,gambling,betting,bet,slot,slots,poker,stake,jackpot,roulette"
    scout_alert_min_score: float = 60.0  # Telegram alert for NEW campaigns scoring at least this

    # --- Caption timing (PLAN 2e): re-time each clip's words with voice isolation + forced alignment ---
    precise_word_timing: bool = True
    # "Who is speaking" (PLAN 2e Part B, transcribe/speakers.py): all = caption everyone;
    # streamer_only = leave out game characters / other people. Needs hf_token + `uv sync --extra speakers`.
    caption_speakers: str = "all"
    hf_token: str | None = None  # Hugging Face READ token (pyannote's diarization model is gated)

    # Online videos longer than this download AUDIO first; only the clipped parts come as video later
    # (a 12-hour VOD: ~700 MB instead of 20–30 GB). 0 = always download the full video.
    audio_first_min_minutes: float = 90

    # --- Video encoding ---
    video_encoder: str = "auto"  # auto | h264_nvenc | libx264

    # --- Studio looks for automatic clips (services/studio/bridge.py) ---
    # One of the 66 Studio caption styles (e.g. "hormozi_yellow"); "classic" = the clipper's own captions
    auto_caption_style: str = "classic"
    # A saved Studio preset name: its caption look, hook (headline) look, watermark and emoji are used
    auto_studio_preset: str = ""
    # Several looks taken in turn (comma-separated saved preset names / caption style keys), so no two
    # automatic clips in a row look the same (TikTok "unoriginal content", PLAN scaling E). Empty = off
    auto_look_rotation: str = ""
    # Every N-th finished video gets one extra "best moments" clip (2–3 strong moments that weren't
    # rendered, joined) — another clearly edited format (PLAN scaling E). 0 = off
    compilation_every: int = 5

    # --- Worker: "lanes" = clipping / posting / background as 3 processes (a long render never delays
    # a post or its campaign submit), restarted when one crashes; "single" = the old one-process worker
    worker_mode: Literal["lanes", "single"] = "lanes"
    # A2: check watched creators' channels for new long uploads every N minutes (Telegram 📺); 0 = off
    upload_alerts_min: float = 45
    # A7: update yt-dlp once a week (it breaks when YouTube changes); the weekly Telegram report
    auto_update_ytdlp: bool = True
    weekly_report: bool = True

    # --- Desktop app (samclips desktop) ---
    # Open in the tray when you log in to Windows (the real switch is the Startup-folder entry;
    # services/settings_ui keeps the two in step)
    start_with_windows: bool = False
    # Closing the window hides SamClips to the tray (work goes on); False = closing quits it
    close_to_tray: bool = True
    # Size of everything in the window (WebView2 zoom). 0 = auto: undo Windows display scaling
    # (125 % scaling → 80 %), so the app looks the way it was designed
    app_zoom: float = 0.0

    # --- Local web UI / API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000


ENV_FILE = PROJECT_ROOT / ".env"
_state: dict = {"settings": None, "mtime": None}  # cached Settings + the .env time they were read at


def _env_mtime() -> tuple | None:
    """Which .env and when it last changed (None = no .env)."""
    try:
        return (str(ENV_FILE), ENV_FILE.stat().st_mtime_ns)
    except OSError:
        return None


def get_settings() -> Settings:
    """
    The settings, cached — but re-read automatically when .env changes, so a setting changed on
    the dashboard / in Telegram reaches the worker and the live recorder without a restart.
    (Checking the file's time is one tiny system call; the settings are only parsed again on change.)
    """
    mtime = _env_mtime()
    if _state["settings"] is None or mtime != _state["mtime"]:
        # _env_file: read the CURRENT ENV_FILE (tests point it at a temp file)
        _state["settings"], _state["mtime"] = Settings(_env_file=ENV_FILE), mtime
    return _state["settings"]


def _clear_cache() -> None:
    """Forget the cached settings (tests change environment variables and call this)."""
    _state["settings"] = None


get_settings.cache_clear = _clear_cache  # type: ignore[attr-defined] - same API as the old lru_cache


def write_env(name: str, value: str) -> None:
    """Set NAME=value in the project's .env (created if missing; an existing line is replaced in place)."""
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    new, done = [], False
    for ln in lines:
        if ln.startswith(f"{name}="):
            if not done:  # keep the line where it was (the .env stays readable)
                new.append(f"{name}={value}")
                done = True
            continue
        new.append(ln)
    if not done:
        new.append(f"{name}={value}")
    ENV_FILE.write_text("\n".join(new) + "\n", encoding="utf-8")
    _clear_cache()


def unset_env(name: str) -> None:
    """Remove NAME from .env (→ back to the default written in Settings)."""
    if ENV_FILE.exists():
        lines = [ln for ln in ENV_FILE.read_text(encoding="utf-8").splitlines() if not ln.startswith(f"{name}=")]
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _clear_cache()
