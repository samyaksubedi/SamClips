"""
core/logging.py — one-time logging setup.

Logs go to two places:
    * the terminal (coloured, via rich)
    * C:\\SamClipsData\\logs\\samclips.log (rotating, so it never fills the disk)
"""

import logging
import os
from logging.handlers import RotatingFileHandler

from rich.logging import RichHandler

from samclips import paths

# Guard so calling setup_logging() twice doesn't add duplicate handlers
_configured = False


def setup_logging(level: int = logging.INFO) -> None:
    """Configure the root logger for the whole app."""
    global _configured
    if _configured:
        return

    # Make sure the logs folder exists before opening a file in it
    paths.ensure_dirs()

    # Terminal handler: readable, coloured output with timestamps
    console = RichHandler(rich_tracebacks=True, show_path=False, markup=False)
    console.setLevel(level)

    # File handler: max 5 MB per file, keep 5 old files (≈25 MB total)
    file_handler = RotatingFileHandler(
        paths.logs_dir() / "samclips.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    file_handler.setLevel(level)

    # Attach both handlers to the root logger so every module's logger uses them
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(console)
    root.addHandler(file_handler)

    # Quiet down very chatty third-party libraries
    for noisy in ("httpx", "httpcore", "urllib3", "huggingface_hub", "faster_whisper", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Hide Hugging Face's harmless "symlinks not supported on Windows" warning during model download
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    _configured = True
