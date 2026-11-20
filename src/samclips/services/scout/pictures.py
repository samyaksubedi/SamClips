"""
scout/pictures.py — campaign card pictures, saved locally (<data>/campaign_images/, served at /campaign-images).

Why: some sites give pictures through links that expire (Promote.fun's are signed for a few hours),
others may block hot-linking. So every picture is downloaded once and the dashboard shows our copy.

    sync()          download pictures of listed campaigns that aren't saved yet; delete unused files
    local_url(url)  "/campaign-images/<file>" when saved, else the original URL (or None)

A picture's file name comes from its URL without the query string, so a re-signed link
(same picture, new signature) doesn't download it again.
"""

import hashlib
import logging
import mimetypes
from pathlib import Path

import httpx
from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.models import Campaign

log = logging.getLogger(__name__)

_EXTS = (".jpg", ".png", ".webp", ".gif", ".avif")


def folder() -> Path:
    """<data>/campaign_images/"""
    return paths.data_dir() / "campaign_images"


def _stem(url: str) -> str:
    """Stable file name for a picture URL (query string ignored)."""
    return hashlib.sha1(url.split("?")[0].encode("utf-8")).hexdigest()[:16]


def _saved(url: str) -> Path | None:
    """The saved file of this picture, if any (whatever its extension)."""
    stem = _stem(url)
    for ext in _EXTS:
        f = folder() / f"{stem}{ext}"
        if f.exists():
            return f
    return None


def local_url(url: str | None) -> str | None:
    """What the dashboard should load: our saved copy when there is one, else the site's URL."""
    if not url:
        return None
    f = _saved(url)
    return f"/campaign-images/{f.name}" if f else url


def sync() -> int:
    """Save missing pictures of currently listed campaigns; remove files no campaign uses. Returns saved count."""
    folder().mkdir(parents=True, exist_ok=True)
    with session_scope() as s:
        urls = {u for u in s.scalars(select(Campaign.image_url).where(Campaign.status != "gone")).all() if u}
    saved = 0
    for url in urls:
        if _saved(url) is None and _download(url):
            saved += 1
    # Clean up pictures of campaigns that are gone
    keep = {_stem(u) for u in urls}
    for f in folder().iterdir():
        if f.stem not in keep:
            f.unlink(missing_ok=True)
    log.info("Campaign pictures: %d saved, %d listed", saved, len(urls))
    return saved


def _download(url: str) -> bool:
    """Download one picture (extension from its content type). False when it fails."""
    try:
        resp = httpx.get(url, timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
    except httpx.HTTPError as exc:
        log.debug("Picture download failed %s: %s", url, exc)
        return False
    kind = resp.headers.get("content-type", "").split(";")[0].strip()
    if resp.status_code != 200 or not kind.startswith("image/"):
        return False
    ext = {"image/jpeg": ".jpg"}.get(kind) or mimetypes.guess_extension(kind) or ".jpg"
    if ext not in _EXTS:
        ext = ".jpg"
    (folder() / f"{_stem(url)}{ext}").write_bytes(resp.content)
    return True
