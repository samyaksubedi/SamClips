"""
vision/shots.py — find camera cuts (where the picture suddenly changes to a new shot).

Why: after a cut the person can be somewhere completely different (wide shot → close-up,
host → guest, gameplay → full-screen cam). Each shot therefore gets its own crop/layout.
"""

import logging
from pathlib import Path

log = logging.getLogger(__name__)


def detect_cuts(video: Path, start: float, end: float, threshold: float = 27.0) -> list[float]:
    """
    Return the times (seconds in the source) where a new shot starts, between start and end.

    Uses PySceneDetect's ContentDetector: it compares colour/brightness of consecutive frames
    and reports a cut when the change is bigger than `threshold`.
    """
    try:
        from scenedetect import ContentDetector, detect

        scenes = detect(
            str(video),
            ContentDetector(threshold=threshold, min_scene_len=12),  # ignore "shots" shorter than 12 frames
            start_time=float(start),
            end_time=float(end),
        )
    except Exception as exc:  # pragma: no cover - depends on video decoding
        log.warning("Shot detection failed (%s) — treating the clip as one shot", exc)
        return []

    # Each scene is (start, end); the start of every scene after the first is a cut
    cuts = [scene_start.get_seconds() for scene_start, _ in scenes[1:]]
    return [round(t, 3) for t in cuts if start < t < end]
