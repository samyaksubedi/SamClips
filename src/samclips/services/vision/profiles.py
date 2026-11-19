"""
vision/profiles.py — get a source's facecam box, using caches before detecting.

Lookup order:
    1. sources/<id>/facecam.json      already decided for this exact video
    2. layout_profiles table          same channel seen before (streamers keep their layout)
    3. detect_facecam()               analyse the video (and save the result to 1 + 2)
Manual overrides (`samclips facecam ...`) write to both caches too.
"""

import json
import logging
from pathlib import Path

from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.ffmpeg import VideoInfo
from samclips.core.models import LayoutProfile
from samclips.services.ingest.service import read_meta
from samclips.services.vision.facecam import Facecam, detect_facecam

log = logging.getLogger(__name__)


def _cache_file(source_id: int) -> Path:
    """Per-video cache file."""
    return paths.source_dir(source_id) / "facecam.json"


def get_facecam(source_id: int, video: Path, info: VideoInfo, *, redetect: bool = False) -> Facecam | None:
    """Return the facecam box for a source (None = no facecam)."""
    # --- 1. Per-video cache ---
    cache = _cache_file(source_id)
    if cache.exists() and not redetect:
        data = json.loads(cache.read_text(encoding="utf-8"))
        return Facecam(**data["facecam"]) if data.get("facecam") else None

    # --- 2. Channel profile (scaled if this VOD has a different resolution) ---
    meta = read_meta(source_id)
    channel_key = meta.get("channel_key")
    if channel_key and not redetect:
        with session_scope() as s:
            profile = s.scalars(select(LayoutProfile).where(LayoutProfile.channel_key == channel_key)).first()
            if profile is not None:
                cam = _scaled(profile.facecam, profile.source_width, profile.source_height, info)
                log.info("Using saved layout of channel %s: %s", profile.channel_name or channel_key, cam)
                _save_source_cache(source_id, cam)
                return cam

    # --- 3. Detect, then remember for this video and this channel ---
    cam = detect_facecam(video, info)
    _save_source_cache(source_id, cam)
    if channel_key:
        save_channel_profile(channel_key, meta.get("channel_name"), cam, info)
    return cam


def set_facecam(source_id: int, cam: Facecam | None, info: VideoInfo) -> None:
    """Manual override: store the box (or 'no facecam') for this video and its channel."""
    _save_source_cache(source_id, cam)
    meta = read_meta(source_id)
    if meta.get("channel_key"):
        save_channel_profile(meta["channel_key"], meta.get("channel_name"), cam, info)


def save_channel_profile(channel_key: str, channel_name: str | None, cam: Facecam | None, info: VideoInfo) -> None:
    """Insert or update the channel's layout profile."""
    with session_scope() as s:
        profile = s.scalars(select(LayoutProfile).where(LayoutProfile.channel_key == channel_key)).first()
        if profile is None:
            profile = LayoutProfile(channel_key=channel_key)
            s.add(profile)
        profile.channel_name = channel_name
        profile.facecam = cam.to_dict() if cam else None
        profile.source_width, profile.source_height = info.width, info.height


def _save_source_cache(source_id: int, cam: Facecam | None) -> None:
    """Write facecam.json for one video."""
    path = _cache_file(source_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"facecam": cam.to_dict() if cam else None}, indent=2), encoding="utf-8")


def _scaled(data: dict | None, src_w: int, src_h: int, info: VideoInfo) -> Facecam | None:
    """Rescale a saved box measured at src_w x src_h to this video's resolution."""
    if not data:
        return None
    sx = info.width / src_w if src_w else 1.0
    sy = info.height / src_h if src_h else 1.0
    return Facecam(
        x=int(data["x"] * sx),
        y=int(data["y"] * sy),
        w=int(data["w"] * sx),
        h=int(data["h"] * sy),
        confidence=data.get("confidence", 1.0),
        method=data.get("method", "profile"),
    )
