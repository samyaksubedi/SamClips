"""
render/logo.py — put a logo campaign's logo on a finished clip, and prove it's there (PLAN L).

Logo campaigns pay for ANY clips of a topic as long as the brand's logo sits in a fixed corner
(e.g. bottom-right, ~15 % of the width). After the normal render:

    burn(clip, logo, corner, size_pct)   overlay the logo in that corner (re-encoded once, in place)
    check(clip, logo, corner, size_pct)  grab a frame and look for the logo exactly there
                                         (OpenCV template match) — a clip that fails is never posted

Corners: top_left · top_right · bottom_left · bottom_right · center. The margin keeps it clear of the
platforms' own buttons (TikTok / Reels draw their icons on the right edge — campaigns usually still
ask for bottom-right, so we only keep a small safe margin, not move it).
"""

import logging
from pathlib import Path

import cv2
import numpy as np

from samclips.core import ffmpeg

log = logging.getLogger(__name__)

CORNERS = ("top_left", "top_right", "bottom_left", "bottom_right", "center")
DEFAULT_SIZE_PCT = 15.0  # logo width as % of the video width when the rules don't say
MARGIN_PCT = 4.0  # distance from the edges, % of the video width
MATCH_MIN = 0.6  # template-match score that counts as "the logo is there"


def _position(corner: str, margin: str = "M") -> tuple[str, str]:
    """ffmpeg overlay x / y expressions for a corner (W/H = video, w/h = logo, M = margin in px)."""
    corner = corner if corner in CORNERS else "bottom_right"
    x = {"left": margin, "right": f"W-w-{margin}"}
    y = {"top": margin, "bottom": f"H-h-{margin}"}
    if corner == "center":
        return "(W-w)/2", "(H-h)/2"
    vert, horiz = corner.split("_")
    return x[horiz], y[vert]


def burn(clip: Path, logo: Path, corner: str = "bottom_right", size_pct: float | None = None) -> None:
    """Overlay the logo on the whole clip in `corner`, `size_pct` % of the video width (in place)."""
    info = ffmpeg.probe(clip)
    size = max(2.0, min(60.0, size_pct or DEFAULT_SIZE_PCT))
    logo_w = max(16, int(info.width * size / 100) // 2 * 2)
    margin = int(info.width * MARGIN_PCT / 100)
    x, y = _position(corner, str(margin))
    out = clip.with_name(clip.stem + ".logo.mp4")
    graph = f"[1:v]scale={logo_w}:-2[lg];[0:v][lg]overlay={x}:{y}:format=auto[v]"
    ffmpeg.run_ffmpeg([
        "-i", str(clip), "-i", str(logo), "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        *ffmpeg.video_encoder_args(), "-c:a", "copy", "-movflags", "+faststart", str(out),
    ])  # fmt: skip
    out.replace(clip)
    log.info("Logo burned into %s (%s, %.0f%% wide)", clip.name, corner, size)


def _frame(clip: Path, at: float) -> np.ndarray | None:
    """One BGR frame of the clip at `at` seconds."""
    import subprocess

    info = ffmpeg.probe(clip)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(clip), "-frames:v", "1",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
    if len(raw) < info.width * info.height * 3:
        return None
    return np.frombuffer(raw[: info.width * info.height * 3], dtype=np.uint8).reshape(info.height, info.width, 3)


def check(clip: Path, logo: Path, corner: str = "bottom_right", size_pct: float | None = None) -> bool:
    """Is the logo visible in its corner? (template match on a frame 1 s in, logo scaled like burn)"""
    frame = _frame(clip, 1.0)
    pic = cv2.imread(str(logo), cv2.IMREAD_UNCHANGED)
    if frame is None or pic is None:
        return False
    h, w = frame.shape[:2]
    size = max(2.0, min(60.0, size_pct or DEFAULT_SIZE_PCT))
    lw = max(16, int(w * size / 100) // 2 * 2)
    lh = max(2, int(pic.shape[0] * lw / pic.shape[1]))
    # Flatten transparency onto the frame's own corner colour isn't possible here → compare on grey
    # edges, which survive any background (the logo's outline is what makes it recognisable)
    tmpl = cv2.resize(pic[:, :, :3] if pic.ndim == 3 else pic, (lw, lh), interpolation=cv2.INTER_AREA)
    if tmpl.ndim == 2:
        tmpl = cv2.cvtColor(tmpl, cv2.COLOR_GRAY2BGR)
    region = _corner_region(frame, corner, lw, lh)
    if region.shape[0] < lh or region.shape[1] < lw:
        return False
    a = cv2.Canny(cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), 50, 150)
    b = cv2.Canny(cv2.cvtColor(tmpl, cv2.COLOR_BGR2GRAY), 50, 150)
    if not b.any():  # a logo with no edges (a flat colour block) → compare plain grey instead
        a, b = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), cv2.cvtColor(tmpl, cv2.COLOR_BGR2GRAY)
    score = float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).max())
    log.info("Logo check on %s: match %.2f", clip.name, score)
    return score >= MATCH_MIN


def _corner_region(frame: np.ndarray, corner: str, lw: int, lh: int) -> np.ndarray:
    """The part of the frame where the logo should be (its box + some slack around it)."""
    h, w = frame.shape[:2]
    rw, rh = min(w, lw * 2), min(h, lh * 3)
    corner = corner if corner in CORNERS else "bottom_right"
    if corner == "center":
        x0, y0 = (w - rw) // 2, (h - rh) // 2
    else:
        vert, horiz = corner.split("_")
        x0 = 0 if horiz == "left" else w - rw
        y0 = 0 if vert == "top" else h - rh
    return frame[y0 : y0 + rh, x0 : x0 + rw]
