"""
vision/facecam.py — find a streamer's webcam box ("facecam") in a gaming video.

How it works (see PLAN.md, Phase 2a):
    1. look at ~48 frames spread over the whole video and detect faces
    2. the facecam is a SMALL face that stays in the SAME place in many frames
       (game characters move around; the webcam overlay doesn't)
    3. find the box around it: average the edges of all frames — the webcam's border
       stays still, so it shows up as strong straight lines; moving gameplay averages away
    4. if the box is unclear, ask Claude to look at two frames and point it out
Result: the box in SOURCE pixels (x, y, w, h), or None when there is no facecam.
"""

import logging
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from samclips import paths
from samclips.core import claude
from samclips.core.ffmpeg import VideoInfo
from samclips.services.vision.faces import FaceBox, FaceDetector
from samclips.services.vision.frames import grab_frame, save_full_frame

log = logging.getLogger(__name__)

# Analysis resolution (frames are downscaled to this width; results are scaled back up)
ANALYSIS_W = 640


@dataclass
class Facecam:
    """Webcam box in source-video pixels + how sure we are."""

    x: int
    y: int
    w: int
    h: int
    confidence: float  # 0–1
    method: str  # edges | proportional | claude | manual

    def to_dict(self) -> dict:
        """Plain dict for saving as JSON."""
        return asdict(self)

    def normalised(self, info: VideoInfo) -> tuple[float, float, float, float]:
        """Box as fractions of the frame (used to ignore faces inside the cam)."""
        return self.x / info.width, self.y / info.height, self.w / info.width, self.h / info.height


def detect_facecam(video: Path, info: VideoInfo, *, samples: int = 48, use_claude: bool = True) -> Facecam | None:
    """Find the facecam box in `video`, or return None if there isn't one."""
    detector = FaceDetector()

    # --- 1. Sample frames spread across the whole video (skip the very start/end: intros, end screens) ---
    times = np.linspace(info.duration * 0.03, info.duration * 0.97, num=samples)
    frames = [f for f in (grab_frame(video, info, float(t), ANALYSIS_W) for t in times) if f is not None]
    if len(frames) < 8:
        log.info("Facecam: not enough frames to analyse")
        return None

    # --- 2. Detect small faces in every frame and group them by position ---
    clusters: list[list[FaceBox]] = []
    cluster_frames: list[set[int]] = []
    for idx, frame in enumerate(frames):
        for face in detector.detect(frame):
            if face.w > 0.16:  # a big face = full-screen camera, not an overlay cam
                continue
            # Add to the first cluster whose average position is close, else start a new cluster
            for c, members in enumerate(clusters):
                mx = float(np.mean([m.cx for m in members]))
                my = float(np.mean([m.cy for m in members]))
                if abs(face.cx - mx) < 0.04 and abs(face.cy - my) < 0.06:
                    members.append(face)
                    cluster_frames[c].add(idx)
                    break
            else:
                clusters.append([face])
                cluster_frames.append({idx})

    # --- Pick the cluster seen in the most frames; it must be present often enough to be a cam ---
    if not clusters:
        log.info("Facecam: no small static face found")
        return None
    best = max(range(len(clusters)), key=lambda c: len(cluster_frames[c]))
    seen = len(cluster_frames[best])
    if seen < max(4, int(0.3 * len(frames))):
        log.info("Facecam: best face cluster only in %d/%d frames — no facecam", seen, len(frames))
        return None
    members = clusters[best]

    # Median face box (in analysis pixels) — robust against a few odd detections
    fh_px, fw_px = frames[0].shape[:2]
    face = (
        float(np.median([m.x for m in members])) * fw_px,
        float(np.median([m.y for m in members])) * fh_px,
        float(np.median([m.w for m in members])) * fw_px,
        float(np.median([m.h for m in members])) * fh_px,
    )

    # Only frames where the cam face was actually seen (edited videos also have scenes without the cam)
    cam_frames = sorted(cluster_frames[best])

    # --- 3. Persistent edge map over those frames: static borders stay bright, gameplay averages away ---
    edges = np.mean(
        [cv2.Canny(cv2.cvtColor(frames[i], cv2.COLOR_BGR2GRAY), 80, 160) / 255.0 for i in cam_frames], axis=0
    )
    box, found_sides = _box_from_edges(edges, face)
    confidence = found_sides / 4
    method = "edges"

    # Not a plausible cam rectangle → use a face-proportional box instead
    if box is None or not _plausible(box, fw_px, fh_px):
        box, confidence, method = _proportional_box(face, fw_px, fh_px), 0.3, "proportional"

    # --- 4. Unsure → ask Claude, showing two frames where the cam face WAS detected ---
    if confidence < 0.5 and use_claude:
        frame_times = [float(times[i]) for i in cam_frames]
        picks = [frame_times[len(frame_times) // 3], frame_times[(2 * len(frame_times)) // 3]]
        claude_box = _ask_claude(video, info, picks)
        if claude_box is not None:
            sx, sy = fw_px / info.width, fh_px / info.height
            scaled = _snap_to_edges(
                edges, (claude_box[0] * sx, claude_box[1] * sy, claude_box[2] * sx, claude_box[3] * sy)
            )
            # Accept Claude's box only if it's cam-shaped, not most of the screen, and contains the face
            face_cx, face_cy = face[0] + face[2] / 2, face[1] + face[3] / 2
            contains_face = (
                scaled[0] <= face_cx <= scaled[0] + scaled[2] and scaled[1] <= face_cy <= scaled[1] + scaled[3]
            )
            if _plausible(scaled, fw_px, fh_px) and contains_face:
                box, confidence, method = scaled, 0.8, "claude"
            else:
                log.info("Claude's facecam box %s rejected (not plausible / face not inside)", claude_box)

    # --- Scale from analysis pixels back to source pixels ---
    sx, sy = info.width / fw_px, info.height / fh_px
    x, y, w, h = box
    result = Facecam(
        x=int(round(x * sx)),
        y=int(round(y * sy)),
        w=int(round(w * sx)),
        h=int(round(h * sy)),
        confidence=round(confidence, 2),
        method=method,
    )
    log.info("Facecam found: %s (face in %d/%d frames)", result, seen, len(frames))
    return result


def _box_from_edges(edges: np.ndarray, face: tuple[float, float, float, float]) -> tuple[tuple, int]:
    """
    Look left/right/up/down from the face for the strongest persistent straight line.
    Returns ((x, y, w, h), number_of_sides_found_from_real_edges).
    """
    H, W = edges.shape
    fx, fy, fw, fh = face
    found = 0

    # Rows/columns the border lines should span (around the face, not the whole screen)
    row_a, row_b = int(max(0, fy - 0.5 * fh)), int(min(H, fy + fh * 1.8))
    col_a, col_b = int(max(0, fx - 0.5 * fw)), int(min(W, fx + fw * 1.5))

    def best_line(scores: np.ndarray, offset: int) -> int | None:
        """Index of the strongest line if it's clearly a border (mean edge strength ≥ 0.35)."""
        if scores.size == 0 or scores.max() < 0.35:
            return None
        return offset + int(np.argmax(scores))

    # Left border: columns between ~3.5 face-widths left of the face and the face itself
    la, lb = int(max(0, fx - 3.5 * fw)), int(max(0, fx - 0.15 * fw))
    left = best_line(edges[row_a:row_b, la:lb].mean(axis=0), la) if lb > la else None
    # Right border
    ra, rb = int(min(W, fx + fw * 1.15)), int(min(W, fx + fw * 4.5))
    right = best_line(edges[row_a:row_b, ra:rb].mean(axis=0), ra) if rb > ra else None
    # Top border
    ta, tb = int(max(0, fy - 2.5 * fh)), int(max(0, fy - 0.1 * fh))
    top = best_line(edges[ta:tb, col_a:col_b].mean(axis=1), ta) if tb > ta else None
    # Bottom border
    ba, bb = int(min(H, fy + fh * 1.1)), int(min(H, fy + fh * 4.0))
    bottom = best_line(edges[ba:bb, col_a:col_b].mean(axis=1), ba) if bb > ba else None

    # Count real edges, then fill missing sides: frame edge if the face is near it, else a face-based guess
    found = sum(v is not None for v in (left, right, top, bottom))
    left = left if left is not None else (0 if fx < 3.5 * fw else int(fx - 1.2 * fw))
    right = right if right is not None else (W if W - (fx + fw) < 3.5 * fw else int(fx + 2.2 * fw))
    top = top if top is not None else (0 if fy < 2.5 * fh else int(fy - 0.8 * fh))
    bottom = bottom if bottom is not None else (H if H - (fy + fh) < 4 * fh else int(fy + 2.0 * fh))
    if right - left < fw or bottom - top < fh:
        return None, 0
    return (left, top, right - left, bottom - top), found


def _plausible(box: tuple, W: int, H: int) -> bool:
    """A webcam box is roughly 4:3–21:9 shaped and covers less than ~30% of the screen."""
    _x, _y, w, h = box
    aspect = w / max(1, h)
    return 0.9 <= aspect <= 2.4 and (w * h) / (W * H) < 0.3


def _proportional_box(face: tuple, W: int, H: int) -> tuple:
    """Fallback: a 16:9 box ~3 face-widths wide, centred on the face (head and shoulders)."""
    fx, fy, fw, fh = face
    w = min(W, 3.0 * fw)
    h = min(H, w * 9 / 16)
    x = min(max(0, fx + fw / 2 - w / 2), W - w)
    y = min(max(0, fy + fh * 0.6 - h / 2), H - h)
    return x, y, w, h


def _snap_to_edges(edges: np.ndarray, box: tuple, search: float = 0.04) -> tuple:
    """Move each side of `box` to the strongest persistent edge within ±4% of the frame."""
    H, W = edges.shape
    x, y, w, h = box
    dx, dy = int(W * search), int(H * search)
    ya, yb = int(max(0, y)), int(min(H, y + h))
    xa, xb = int(max(0, x)), int(min(W, x + w))

    def snap_col(c: float) -> float:
        a, b = int(max(0, c - dx)), int(min(W, c + dx))
        scores = edges[ya:yb, a:b].mean(axis=0) if b > a and yb > ya else np.array([])
        return float(a + np.argmax(scores)) if scores.size and scores.max() >= 0.3 else c

    def snap_row(r: float) -> float:
        a, b = int(max(0, r - dy)), int(min(H, r + dy))
        scores = edges[a:b, xa:xb].mean(axis=1) if b > a and xb > xa else np.array([])
        return float(a + np.argmax(scores)) if scores.size and scores.max() >= 0.3 else r

    left, right = snap_col(x), snap_col(x + w)
    top, bottom = snap_row(y), snap_row(y + h)
    return left, top, right - left, bottom - top


def _ask_claude(video: Path, info: VideoInfo, times: list[float]) -> tuple | None:
    """Save two full frames and ask Claude for the webcam box (source pixels)."""
    folder = paths.tmp_dir() / "facecam"
    folder.mkdir(parents=True, exist_ok=True)
    images = [save_full_frame(video, t, folder / f"frame_{i}.jpg") for i, t in enumerate(times)]
    schema = {
        "type": "object",
        "properties": {
            "has_facecam": {"type": "boolean"},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "w": {"type": "integer"},
            "h": {"type": "integer"},
        },
        "required": ["has_facecam", "x", "y", "w", "h"],
    }
    prompt = (
        f"Both images are frames ({info.width}x{info.height} pixels) from the same gaming livestream. "
        "Is there a webcam/facecam overlay showing the streamer? If yes, give the bounding box of the whole "
        "webcam rectangle in pixels (x, y = top-left corner). If no, set has_facecam=false and zeros."
    )
    try:
        answer = claude.ask_json(prompt, schema, purpose="facecam_box", images=images)
    except claude.ClaudeError as exc:
        log.warning("Claude facecam check failed: %s", exc)
        return None
    if not answer.get("has_facecam") or answer.get("w", 0) <= 0 or answer.get("h", 0) <= 0:
        return None
    return answer["x"], answer["y"], answer["w"], answer["h"]
