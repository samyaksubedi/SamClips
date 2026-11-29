"""
vision/analyzer.py — decide HOW each part of a clip is framed.

Input:  the kept time ranges of a clip (after silence cutting) + optional facecam box.
Output: a list of Segments. Each segment = one piece of one camera shot, with a layout:

    face_track     one person: a 9:16 window that smoothly follows their face
    dual           two people in the same shot: both faces stacked top/bottom
    facecam_split  gaming: webcam on top, gameplay below
    fit_blur       nobody on screen (slides, b-roll, gameplay without cam):
                   the whole frame in the middle on a blurred copy of itself
    center_crop / fit   fixed layouts a template can force

Pipeline: find camera cuts → split the kept ranges at cuts → sample frames 3×/s →
detect faces → pick a layout per shot → compute crop positions (with smoothing).
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from samclips.core.ffmpeg import VideoInfo
from samclips.services.vision.facecam import Facecam
from samclips.services.vision.faces import FaceBox, FaceDetector
from samclips.services.vision.frames import read_frames
from samclips.services.vision.shots import detect_cuts

log = logging.getLogger(__name__)

# Layouts the template can force without any analysis
FIXED_LAYOUTS = ("center_crop", "fit", "fit_blur", "facecam_split")
# Faces smaller than this (fraction of frame width) are ignored as background people
MIN_FACE_W = 0.035
# Samples per second used for face analysis
SAMPLE_FPS = 3.0


@dataclass
class Segment:
    """One piece of the final clip: source time range [a, b) + how to frame it."""

    a: float
    b: float
    layout: str
    # Layout-specific numbers, e.g. {"keyframes": [(t, x), ...]} or {"faces": [cx1, cx2]}
    params: dict = field(default_factory=dict)

    @property
    def duration(self) -> float:
        """Length in seconds."""
        return self.b - self.a


def plan_segments(
    video: Path,
    info: VideoInfo,
    keep: list[tuple[float, float]],
    *,
    layout: str = "auto",
    facecam: Facecam | None = None,
    speech: list[tuple[float, float]] | None = None,
) -> list[Segment]:
    """
    Turn the clip's kept ranges into framed segments (see module docstring).
    `speech` = (start, end) of the spoken words: with 3+ people the window follows whoever talks.
    """
    start, end = keep[0][0], keep[-1][1]

    # --- Template forces a fixed layout → no analysis needed ---
    if layout in FIXED_LAYOUTS and not (layout == "facecam_split" and facecam is None):
        return [Segment(a, b, layout, _facecam_params(facecam) if layout == "facecam_split" else {}) for a, b in keep]

    # --- 1. Camera cuts, and split every kept range at them (one shot per segment) ---
    cuts = detect_cuts(video, start, end)
    pieces = _split_at_cuts(keep, cuts)
    shot_bounds = [start, *cuts, end]

    # --- 2. Sample frames and detect faces ---
    # Faces inside the facecam overlay are kept apart: they tell us whether the cam is on screen
    # in this shot, but they must not steer face tracking.
    detector = FaceDetector()
    bodies = None  # people detector, made only when a frame has no face (it's slower)
    cam_norm = facecam.normalised(info) if facecam else None
    samples: list[tuple[float, list[FaceBox]]] = []
    body_samples: dict[float, list[FaceBox]] = {}  # time → people found where no face was
    motion: dict[float, list[tuple[float, float]]] = {}  # time → [(face cx, mouth-area motion)]
    cam_seen: dict[float, bool] = {}
    prev_patches: list[tuple[float, np.ndarray]] = []
    for t, frame in read_frames(video, info, start, end - start, fps=SAMPLE_FPS):
        all_faces = [f for f in detector.detect(frame) if f.w >= MIN_FACE_W * 0.6]
        in_cam = [f for f in all_faces if cam_norm and f.inside(cam_norm) and f.w <= 0.16]
        cam_seen[t] = bool(in_cam)
        faces = [f for f in all_faces if f not in in_cam and f.w >= MIN_FACE_W]
        samples.append((t, faces))
        # Body fallback (PLAN G): nobody's face visible and no gaming facecam → look for whole people
        if not faces and facecam is None:
            if bodies is None:
                from samclips.services.vision.bodies import BodyDetector

                bodies = BodyDetector()
            found = bodies.detect(frame)
            if found:
                body_samples[t] = found
        # Active speaker (PLAN G): how much each face's mouth area changed since the last sample
        if len(faces) >= 2:
            patches = [(f.cx, _mouth_patch(frame, f)) for f in faces]
            motion[t] = [(cx, _patch_motion(p, cx, prev_patches)) for cx, p in patches]
            prev_patches = patches
        else:
            prev_patches = []

    # --- 3. Decide the layout for each shot ---
    shot_plans = []
    for s_a, s_b in zip(shot_bounds[:-1], shot_bounds[1:], strict=True):
        shot_samples = [(t, f) for t, f in samples if s_a <= t < s_b]
        # The facecam only counts for this shot if its face is actually visible in it
        # (edited videos cut to memes / full-screen cam where the overlay isn't there)
        cam_ratio = sum(cam_seen[t] for t, _ in shot_samples) / max(1, len(shot_samples))
        shot_cam = facecam if (facecam is not None and cam_ratio >= 0.3) else None
        extra = {"bodies": body_samples, "motion": motion, "speech": speech or []}
        shot_plans.append((s_a, s_b, _plan_shot(shot_samples, info, shot_cam, extra)))

    # --- 4. Give every piece the plan of the shot it belongs to ---
    segments = []
    for a, b in pieces:
        mid = (a + b) / 2
        plan_layout, params = next((p for s_a, s_b, p in shot_plans if s_a <= mid < s_b), shot_plans[-1][2])
        segments.append(Segment(a, b, plan_layout, params))

    summary = ", ".join(f"{s.layout}:{s.duration:.1f}s" for s in segments)
    log.info("Layout plan (%d cuts): %s", len(cuts), summary)
    return segments


def _split_at_cuts(
    keep: list[tuple[float, float]], cuts: list[float], min_piece: float = 0.3
) -> list[tuple[float, float]]:
    """Split ranges at cut times, but never create pieces shorter than `min_piece` seconds."""
    pieces: list[tuple[float, float]] = []
    for a, b in keep:
        current = a
        for c in cuts:
            if current + min_piece <= c <= b - min_piece:
                pieces.append((current, c))
                current = c
        pieces.append((current, b))
    return pieces


def _facecam_params(facecam: Facecam | None) -> dict:
    """Parameters for the facecam_split layout."""
    return {"cam": [facecam.x, facecam.y, facecam.w, facecam.h]} if facecam else {}


def _plan_shot(
    shot_samples: list[tuple[float, list[FaceBox]]],
    info: VideoInfo,
    facecam: Facecam | None,
    extra: dict | None = None,
) -> tuple[str, dict]:
    """
    Choose a layout (+ its parameters) for one camera shot.
    `extra` = {"bodies": time → people, "motion": time → mouth motion per face, "speech": word ranges}.
    """
    extra = extra or {}
    n = max(1, len(shot_samples))
    with_face = [s for s in shot_samples if s[1]]
    big_face = [s for s in shot_samples if s[1] and s[1][0].w > 0.12]

    # Gaming with a facecam: split layout, unless this shot is a full-screen camera ("just chatting")
    if facecam is not None:
        if len(big_face) / n >= 0.5:
            return "face_track", {"keyframes": _track(shot_samples, info)}
        return "facecam_split", _facecam_params(facecam)

    # Nobody's face visible: follow a whole person if one is there (turned away, far, walking) —
    # else show the whole frame on a blurred background
    if len(with_face) / n < 0.35:
        bodies = extra.get("bodies") or {}
        body_samples = [(t, bodies.get(t, [])) for t, _f in shot_samples]
        if sum(1 for _t, b in body_samples if b) / n >= 0.5:
            return "face_track", {"keyframes": _track(body_samples, info), "follow": "body"}
        return "fit_blur", {}

    # 3+ people (panel, group): follow whoever is talking, with a minimum hold so it doesn't flicker
    crowded = sum(1 for _t, f in shot_samples if len(f) >= 3) / n >= 0.5
    if crowded:
        centres = _speaker_centres(shot_samples, extra.get("motion") or {}, extra.get("speech") or [])
        if centres is not None:
            return "face_track", {"keyframes": _smooth(centres, shot_samples, info), "follow": "speaker"}

    # Two people visible most of the time, far apart → stack both
    pair = _two_people(shot_samples)
    if pair is not None:
        return "dual", {"faces": pair}

    # One main person → follow their face
    return "face_track", {"keyframes": _track(shot_samples, info)}


# ---------------------------------------------------------------- active speaker (PLAN G)

SPEAKER_HOLD_SEC = 1.5  # once on a speaker, stay at least this long before switching
SPEAKER_MARGIN = 1.3  # another face must move this much more than the current one to take over


def _mouth_patch(frame: np.ndarray, f: FaceBox) -> np.ndarray:
    """The lower part of a face (mouth + chin) as a small grey patch, for motion comparison."""
    import cv2

    h, w = frame.shape[:2]
    x0, x1 = int(f.x * w), int((f.x + f.w) * w)
    y0, y1 = int((f.y + f.h * 0.55) * h), int(min(1.0, f.y + f.h * 1.05) * h)
    crop = frame[max(0, y0) : max(y0 + 2, y1), max(0, x0) : max(x0 + 2, x1)]
    if crop.size == 0:
        return np.zeros((16, 24), dtype=np.float32)
    grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (24, 16)).astype(np.float32)


def _patch_motion(patch: np.ndarray, cx: float, prev: list[tuple[float, np.ndarray]]) -> float:
    """Mean change vs the same face in the previous sample (nearest by position; 0 if none)."""
    if not prev:
        return 0.0
    pcx, p = min(prev, key=lambda q: abs(q[0] - cx))
    if abs(pcx - cx) > 0.06:
        return 0.0  # a different person — no comparison
    return float(np.mean(np.abs(patch - p)))


def _speaking(t: float, speech: list[tuple[float, float]]) -> bool:
    """Is someone speaking around time t (±0.3 s)?"""
    return any(a - 0.3 <= t <= b + 0.3 for a, b in speech)


def _speaker_centres(
    shot_samples: list[tuple[float, list[FaceBox]]],
    motion: dict[float, list[tuple[float, float]]],
    speech: list[tuple[float, float]],
) -> list[float | None] | None:
    """
    Per sample: the horizontal centre of the person talking. While words are spoken, the face whose
    mouth area moves most takes over — only after the current one was held SPEAKER_HOLD_SEC and only
    if it moves clearly more (SPEAKER_MARGIN). None = no motion data (fall back to other layouts).
    """
    if not any(motion.get(t) for t, _f in shot_samples):
        return None
    current: float | None = None
    since = -1e9
    out: list[float | None] = []
    for t, faces in shot_samples:
        moves = motion.get(t) or []
        if moves and _speaking(t, speech):
            best_cx, best_m = max(moves, key=lambda m: m[1])
            cur_m = next((m for cx, m in moves if current is not None and abs(cx - current) < 0.06), 0.0)
            if current is None or (t - since >= SPEAKER_HOLD_SEC and best_m > cur_m * SPEAKER_MARGIN + 0.5):
                if current is None or abs(best_cx - current) >= 0.06:
                    since = t
                current = best_cx
        if current is not None and faces:
            # Stay locked on the same person as they move a little
            current = min(faces, key=lambda f: abs(f.cx - current)).cx
        out.append(current)
    return out


def _two_people(shot_samples: list[tuple[float, list[FaceBox]]]) -> list[list[float]] | None:
    """
    If two similar-sized faces are side by side in most samples, return their
    [[cx, cy], [cx, cy]] positions (left person first). Otherwise None.
    """
    pairs = []
    for _t, faces in shot_samples:
        if len(faces) < 2:
            continue
        a, b = faces[0], faces[1]
        # Both need to be real participants: similar size, clearly apart horizontally
        if b.w >= 0.6 * a.w and abs(a.cx - b.cx) > 0.25:
            left, right = sorted((a, b), key=lambda f: f.cx)
            pairs.append((left.cx, left.cy, right.cx, right.cy))
    if len(pairs) < 0.6 * max(1, len(shot_samples)):
        return None
    med = np.median(np.array(pairs), axis=0)
    return [[float(med[0]), float(med[1])], [float(med[2]), float(med[3])]]


def _track(shot_samples: list[tuple[float, list[FaceBox]]], info: VideoInfo) -> list[list[float]]:
    """
    Smooth face-following crop positions for one shot.

    Returns keyframes [[source_time, crop_left_x_pixels], ...] for a full-height 9:16 window.
    Smoothing rules (so the camera feels calm, not shaky):
      * follow the same person (nearest to the previous position), not whoever is biggest
      * dead zone: ignore small movements inside the middle part of the window
      * ease toward the new position instead of jumping
    """
    # --- Face centre per sample (None if no face), sticking to the same person ---
    centres: list[float | None] = []
    prev: float | None = None
    for _t, faces in shot_samples:
        if not faces:
            centres.append(None)
            continue
        choice = min(faces, key=lambda f: abs(f.cx - prev)) if prev is not None else faces[0]
        centres.append(choice.cx)
        prev = choice.cx
    return _smooth(centres, shot_samples, info)


def _smooth(
    centres: list[float | None], shot_samples: list[tuple[float, list[FaceBox]]], info: VideoInfo
) -> list[list[float]]:
    """
    Camera-operator motion for a list of subject centres (face, body or speaker): gaps filled,
    single-frame glitches removed, a dead zone (hold still for small moves) and easing (glide, don't
    jump). Returns keyframes [[source_time, crop_left_x_pixels], ...] for a full-height 9:16 window.
    """
    crop_w = info.height * 9 / 16
    crop_w_norm = crop_w / info.width
    max_x = info.width - crop_w

    # --- Fill gaps with the nearest known position ---
    known = [c for c in centres if c is not None]
    if not known:
        return [[shot_samples[0][0] if shot_samples else 0.0, max_x / 2]]
    filled, last = [], known[0]
    for c in centres:
        last = c if c is not None else last
        filled.append(last)

    # --- Median filter (removes single-frame detection glitches) ---
    arr = np.array(filled)
    med = np.array([np.median(arr[max(0, i - 2) : i + 3]) for i in range(len(arr))])

    # --- Dead zone + easing ---
    dead_zone = 0.18 * crop_w_norm
    target = cam = float(med[0])
    keyframes = []
    for (t, _faces), c in zip(shot_samples, med, strict=True):
        if abs(c - target) > dead_zone:
            target = float(c)
        cam += (target - cam) * 0.35  # move 35% of the way each sample → smooth pan
        x = min(max(0.0, cam * info.width - crop_w / 2), max_x)
        keyframes.append([round(t, 3), round(x, 1)])

    # Drop keyframes that barely move (keeps the ffmpeg expression short)
    simplified = [keyframes[0]]
    for kf in keyframes[1:]:
        if abs(kf[1] - simplified[-1][1]) > 3:
            simplified.append(kf)
    if simplified[-1] is not keyframes[-1]:
        simplified.append(keyframes[-1])
    return simplified
