"""
scout/logo.py — a logo campaign's logo file + where it goes (PLAN L).

The rules reader (scout/brief.py) writes brief["logo"] = {"url", "corner", "size_pct"} when the rules
require the brand's logo on the video. This module turns that into a picture on disk:

    spec(brief)          {"url", "corner", "size_pct"} or None (not a logo campaign / no file shared)
    fetch(campaign_id)   download the logo once → <data>/campaign_logos/<id>.png (RGBA), None if it
                         can't be had (link missing, not a picture, Drive folder) → the user is told
    for_source(options)  (png, corner, size_pct) for a video made for a logo campaign, else None

Google Drive file links (…/file/d/<id>/view) are fetched through Drive's direct download link.
"""

import io
import logging
import re
from pathlib import Path

import httpx
from PIL import Image

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.models import Campaign

log = logging.getLogger(__name__)

_DRIVE_FILE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:export=download&)?id=)([\w-]{10,})")


def spec(brief: dict | None) -> dict | None:
    """The logo rule of a brief (url may come from the shared resources), None if there is none."""
    if not brief:
        return None
    logo = dict(brief.get("logo") or {})
    if not logo:
        return None
    if not logo.get("url"):
        # The rules say "add our logo" and the file is one of the shared resources
        for r in brief.get("resources") or []:
            if r.get("url") and "logo" in f"{r.get('what', '')} {r.get('purpose', '')}".lower():
                logo["url"] = r["url"]
                break
    logo.setdefault("corner", "bottom_right")
    return logo


def logo_path(campaign_id: int) -> Path:
    """Where a campaign's logo picture is kept."""
    return paths.data_dir() / "campaign_logos" / f"{int(campaign_id)}.png"


def _direct(url: str) -> str:
    """A Drive file link → its direct-download link; anything else unchanged."""
    m = _DRIVE_FILE.search(url)
    return f"https://drive.google.com/uc?export=download&id={m.group(1)}" if m else url


def fetch(campaign_id: int, refresh: bool = False) -> Path | None:
    """Download + convert the campaign's logo to PNG (cached). None = no usable logo."""
    target = logo_path(campaign_id)
    if target.is_file() and not refresh:
        return target
    with session_scope() as s:
        c = s.get(Campaign, int(campaign_id))
        logo = spec(c.brief if c else None)
    if not logo or not logo.get("url"):
        return None
    try:
        resp = httpx.get(_direct(logo["url"]), follow_redirects=True, timeout=60)
        resp.raise_for_status()
        pic = Image.open(io.BytesIO(resp.content))
        pic.load()
    except Exception as exc:  # not a picture (a folder / a page / a login wall)
        log.warning("Campaign #%d: logo from %s couldn't be used: %s", campaign_id, logo["url"], exc)
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    pic.convert("RGBA").save(target)
    log.info("Campaign #%d: logo saved (%dx%d)", campaign_id, *pic.size)
    return target


def for_source(options: dict) -> tuple[Path, str, float | None] | None:
    """(logo png, corner, size %) for a video made for a logo campaign, else None."""
    cid = options.get("campaign_id")
    if not cid:
        return None
    with session_scope() as s:
        c = s.get(Campaign, int(cid))
        logo = spec(c.brief if c else None)
    if not logo:
        return None
    path = fetch(int(cid))
    if path is None:
        raise LogoMissing(f"campaign #{cid} needs its logo on the video, but the logo file couldn't be fetched")
    return path, logo.get("corner") or "bottom_right", logo.get("size_pct")


class LogoMissing(RuntimeError):
    """A logo campaign whose logo isn't available: its clips must not go out without it."""
