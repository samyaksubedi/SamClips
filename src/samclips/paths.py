"""
paths.py — every folder/file location the app uses.

Nothing else in the code should build data paths by hand; use these helpers so that
changing SAMCLIPS_DATA_DIR moves everything at once.

Layout (default C:\\SamClipsData):
    db\\samclips.db          SQLite database
    sources\\<id>\\           downloaded source video + transcript
    clips\\<id>\\             rendered clips (+ their caption files)
    models\\                 downloaded AI models (Whisper)
    logs\\                   log files
    tmp\\                    scratch files, safe to delete
"""

from pathlib import Path

from samclips.config import get_settings


def data_dir() -> Path:
    """Root folder for all heavy data."""
    return get_settings().data_dir


def db_path() -> Path:
    """SQLite database file."""
    return data_dir() / "db" / "samclips.db"


def sources_dir() -> Path:
    """Folder holding one sub-folder per downloaded source."""
    return data_dir() / "sources"


def source_dir(source_id: int) -> Path:
    """Folder for a single source (video file, transcript, audio)."""
    return sources_dir() / str(source_id)


def clips_dir() -> Path:
    """Folder holding one sub-folder per rendered clip (served to the web UI)."""
    return data_dir() / "clips"


def clip_dir(clip_id: int) -> Path:
    """Folder for a single rendered clip."""
    return clips_dir() / str(clip_id)


def recordings_dir() -> Path:
    """Live recordings: one sub-folder per recording session (segments + chat log)."""
    return data_dir() / "recordings"


def models_dir() -> Path:
    """Where AI models are downloaded/cached."""
    return data_dir() / "models"


def logs_dir() -> Path:
    """Where log files are written."""
    return data_dir() / "logs"


def tmp_dir() -> Path:
    """Scratch space for temporary files."""
    return data_dir() / "tmp"


def browser_dir(name: str) -> Path:
    """A bot browser's own Brave data folder (one per account, see PLAN 4.2), e.g. browser/ask."""
    return data_dir() / "browser" / name


def ensure_dirs() -> None:
    """Create every data folder if it does not exist yet (safe to call many times)."""
    # Loop over all top-level folders and create them (parents=True also creates the root)
    for folder in (db_path().parent, sources_dir(), clips_dir(), recordings_dir(), models_dir(), logs_dir(), tmp_dir()):
        folder.mkdir(parents=True, exist_ok=True)
