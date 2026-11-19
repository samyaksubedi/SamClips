"""
config.py — all app settings in one place.

Values come from (highest priority first):
    1. real environment variables (e.g. SAMCLIPS_CLAUDE_MODEL=opus)
    2. the `.env` file in the project root
    3. the defaults written below
"""

from functools import lru_cache
from pathlib import Path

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

    # --- Claude Code headless ---
    claude_bin: str = "claude"
    claude_model: str = "sonnet"
    claude_timeout_sec: int = 600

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
    # Use a browser's YouTube login for the Viral Indexer when YouTube says "confirm you're not a bot".
    # Empty = off. Examples: "brave", "brave:Profile 2", "chrome". Uses that profile's cookies locally.
    ytdlp_cookies_browser: str | None = None

    # --- Video encoding ---
    video_encoder: str = "auto"  # auto | h264_nvenc | libx264

    # --- Local web UI / API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000


@lru_cache
def get_settings() -> Settings:
    """Return the settings, loaded once and cached for the whole process."""
    return Settings()
