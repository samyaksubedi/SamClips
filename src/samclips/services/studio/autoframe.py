"""
studio/autoframe.py — Studio's "Auto-frame" button (PLAN "Scaling safely" G).

Looks at the used part of the video, finds the people (faces; whole bodies when no face shows) and
moves each crop box onto one of them: box 1 on the main person, box 2 on the second, … — in the
order the layout fills its tiles (left person → first tile). Box sizes stay as they are; the face
lands in the upper third of its tile (where people expect a face in a vertical video).
"""

import logging
from pathlib import Path

import numpy as np

from samclips.core.ffmpeg import VideoInfo
from samclips.services.studio import geometry
from samclips.services.studio.schemas import Project, ranges
from samclips.services.vision.faces import FaceDetector
from samclips.services.vision.frames import read_frames

log = logging.getLogger(__name__)

SAMPLES = 24  # frames looked at across the used part
FACE_AT = 0.33  # face centre at 1/3 of the crop height


def _tile_count(project: Project) -> int:
    """How many crop boxes the layout uses."""
    return len([t for t in geometry.plan(project).tiles if not t.media]) or 1


def _people(project: Project) -> list[tuple[float, float, float]]:
    """
    People in the used part: [(cx, cy, size)] as fractions of the frame, main person first.
    Each person = the median position of a cluster of detections (same person across frames).
    """
    src = project.source
    info = VideoInfo(width=src.width, height=src.height, duration=src.duration, fps=src.fps, has_audio=src.has_audio)
    parts = ranges(project)
    span = sum(b - a for a, b in parts) or 1.0
    detector = FaceDetector()
    body = None
    points: list[tuple[float, float, float]] = []
    fps = max(0.2, SAMPLES / span)  # ~SAMPLES frames spread over all used parts together
    for a, b in parts:
        for _t, frame in read_frames(Path(src.path), info, a, b - a, fps=fps):
            found = detector.detect(frame)
            if not found:  # nobody's face → whole people (turned away, far)
                if body is None:
                    from samclips.services.vision.bodies import BodyDetector

                    body = BodyDetector()
                found = body.detect(frame)
            points += [(f.cx, f.cy, f.w) for f in found if f.w >= 0.03]
    # Cluster by horizontal position: detections closer than 12 % of the width = the same person
    clusters: list[list[tuple[float, float, float]]] = []
    for p in sorted(points):
        if clusters and abs(p[0] - float(np.median([q[0] for q in clusters[-1]]))) < 0.12:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    # A real person shows up in a good share of the frames (not one stray detection)
    people = [c for c in clusters if len(c) >= max(2, len(points) // 10)]
    people.sort(key=lambda c: -len(c) * float(np.median([q[2] for q in c])))  # seen often + big = main
    return [(float(np.median([q[0] for q in c])), float(np.median([q[1] for q in c])),
             float(np.median([q[2] for q in c]))) for c in people]  # fmt: skip


def autoframe(project: Project) -> tuple[Project, int]:
    """Move the crop boxes onto the people found. Returns (project, how many people were found)."""
    people = _people(project)
    if not people:
        return project, 0
    n = min(_tile_count(project), len(people), len(project.framing.crops))
    chosen = sorted(people[:n], key=lambda p: p[0])  # left person → first tile (reads naturally)
    p = geometry.plan(project)
    src_h = max(1, project.source.height)
    for i, (cx, cy, _size) in enumerate(chosen):
        box = project.framing.crops[i]
        # The crop's real height (fraction) comes from its tile's shape
        tile = next((t for t in p.tiles if t.slot == i and not t.media), None)
        h_frac = (tile.crop[3] / src_h) if tile else box.w
        box.x = float(min(max(0.0, cx - box.w / 2), 1.0 - box.w))
        box.y = float(min(max(0.0, cy - h_frac * FACE_AT), max(0.0, 1.0 - h_frac)))
    log.info("Auto-frame: %d people found, %d boxes placed", len(people), n)
    return project, len(people)
