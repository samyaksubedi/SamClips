"""
render/layouts.py — ffmpeg filter recipes that turn one segment into a 1080x1920 frame.

Every layout takes one input label (the trimmed segment) and produces one output label,
always exactly 1080x1920 with square pixels, so all segments can be joined with concat.

    face_track     crop window that follows the face (x position changes over time)
    dual           two face crops stacked (top = left person, bottom = right person)
    facecam_split  webcam crop on top + gameplay crop below
    fit_blur       full frame in the middle, blurred zoomed copy behind it
    center_crop    fixed centre crop
    fit            full frame with black bars
"""

from samclips.core.ffmpeg import VideoInfo
from samclips.services.vision.analyzer import Segment

OUT_W, OUT_H = 1080, 1920


def _even(v: float) -> int:
    """Round down to an even integer (video encoders need even sizes)."""
    v = int(v)
    return v - v % 2


def caption_y_for(segments: list[Segment]) -> int | None:
    """
    Where captions should sit for this clip (None = use the template's position).

    Split layouts look best with captions on the seam between the two halves.
    """
    total: dict[str, float] = {}
    for s in segments:
        total[s.layout] = total.get(s.layout, 0.0) + s.duration
    dominant = max(total, key=total.get)
    if dominant == "facecam_split":
        cam_seg = next(s for s in segments if s.layout == "facecam_split")
        return facecam_top_height(cam_seg.params["cam"])
    if dominant == "dual":
        return OUT_H // 2
    return None


def facecam_top_height(cam: list[int]) -> int:
    """Height of the webcam area on top: keep the cam's shape, but between 25% and 40% of the screen."""
    _x, _y, w, h = cam
    return _even(min(max(OUT_W * h / max(1, w), 480), 760))


def build(seg: Segment, info: VideoInfo, src: str, out: str) -> list[str]:
    """Return ffmpeg filter lines that read label `src` and write a 1080x1920 label `out`."""
    W, H = info.width, info.height

    # --- Already-vertical sources are simply fitted, whatever the layout ---
    if W / H <= 9 / 16 + 0.02:
        return [f"[{src}]{_fit()}[{out}]"]

    if seg.layout == "face_track":
        crop_w = _even(H * 9 / 16)
        x_expr = _x_expression(seg.params.get("keyframes", []), seg.a, max_x=W - crop_w)
        return [f"[{src}]crop=w={crop_w}:h={H}:x='{x_expr}':y=0,scale={OUT_W}:{OUT_H},setsar=1[{out}]"]

    if seg.layout == "dual":
        return _dual(seg, info, src, out)

    if seg.layout == "facecam_split" and seg.params.get("cam"):
        return _facecam_split(seg.params["cam"], info, src, out)

    if seg.layout == "fit_blur":
        return _fit_blur(src, out)

    if seg.layout == "fit":
        return [f"[{src}]{_fit()}[{out}]"]

    # center_crop (and any unknown layout) → fixed centre window
    crop_w = _even(H * 9 / 16)
    return [f"[{src}]crop={crop_w}:{H}:{(W - crop_w) // 2}:0,scale={OUT_W}:{OUT_H},setsar=1[{out}]"]


def _fit() -> str:
    """Scale the whole frame to fit 1080x1920 and pad with black."""
    return (
        f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
        f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )


def _x_expression(keyframes: list[list[float]], seg_start: float, max_x: float) -> str:
    """
    Build an ffmpeg expression for the crop's x position over time.

    Keyframes are [source_time, x]; inside the segment, time `t` starts at 0, so
    keyframe times are shifted by the segment start. Between keyframes x moves linearly.
    Commas are fine because the whole expression is wrapped in single quotes.
    """
    if not keyframes:
        return f"{max_x / 2:.1f}"
    pts = [(t - seg_start, x) for t, x in keyframes]
    if len(pts) == 1:
        return f"{pts[0][1]:.1f}"

    # Build nested if(): after the last keyframe hold its x; between two keyframes interpolate
    expr = f"{pts[-1][1]:.1f}"
    for (t0, x0), (t1, x1) in reversed(list(zip(pts[:-1], pts[1:], strict=True))):
        span = max(t1 - t0, 0.001)
        expr = f"if(lt(t,{t1:.3f}),{x0:.1f}+({x1 - x0:.1f})*(t-{t0:.3f})/{span:.3f},{expr})"
    # Before the first keyframe hold the first x; clip() keeps the window inside the frame
    return f"clip(if(lt(t,{pts[0][0]:.3f}),{pts[0][1]:.1f},{expr}),0,{max_x:.1f})"


def _dual(seg: Segment, info: VideoInfo, src: str, out: str) -> list[str]:
    """Two people: crop around each face (9:8 boxes) and stack them."""
    W, H = info.width, info.height
    half_h = OUT_H // 2  # each person gets 1080x960
    crop_h = _even(H * 0.8)  # a bit tighter than full height → bigger faces
    crop_w = _even(crop_h * OUT_W / half_h)
    lines = [f"[{src}]split=2[{out}_a][{out}_b]"]
    labels = []
    for i, (cx, cy) in enumerate(seg.params["faces"]):
        # Centre each window on its face (face slightly above centre looks natural)
        x = int(min(max(0, cx * W - crop_w / 2), W - crop_w))
        y = int(min(max(0, cy * H - crop_h * 0.42), H - crop_h))
        label = f"{out}_p{i}"
        lines.append(f"[{out}_{'ab'[i]}]crop={crop_w}:{crop_h}:{x}:{y},scale={OUT_W}:{half_h}[{label}]")
        labels.append(label)
    lines.append(f"[{labels[0]}][{labels[1]}]vstack=inputs=2,setsar=1[{out}]")
    return lines


def _facecam_split(cam: list[int], info: VideoInfo, src: str, out: str) -> list[str]:
    """Webcam on top (sharpened a little, since it gets enlarged), gameplay below."""
    W, H = info.width, info.height
    cx, cy, cw, ch = cam
    top_h = facecam_top_height(cam)
    bottom_h = OUT_H - top_h

    # --- Webcam crop: trim the cam box to exactly the top area's shape (centred) ---
    target_aspect = OUT_W / top_h
    if cw / ch > target_aspect:
        new_w = _even(ch * target_aspect)
        cam_crop = (new_w, _even(ch), cx + (cw - new_w) // 2, cy)
    else:
        # Cam is taller than the top area → cut height. Keep the UPPER part (heads are high in a
        # webcam; sponsor bars/names usually sit at the bottom), only 25% of the trim from the top.
        new_h = _even(cw / target_aspect)
        cam_crop = (_even(cw), new_h, cx, cy + int((ch - new_h) * 0.25))

    # --- Gameplay crop: full height, shaped like the bottom area, centred, but avoid the cam ---
    game_w = min(W, _even(H * OUT_W / bottom_h))
    game_x = (W - game_w) // 2
    overlap = min(game_x + game_w, cx + cw) - max(game_x, cx)
    if overlap > 0:
        # Shift the window away from the cam if that doesn't move it too far from the action (centre)
        shifted = cx - game_w if cx + cw / 2 > W / 2 else cx + cw
        shifted = int(min(max(0, shifted), W - game_w))
        if abs(shifted - game_x) <= 0.2 * W:
            game_x = shifted

    return [
        f"[{src}]split=2[{out}_c][{out}_g]",
        # Small webcams get enlarged 3x+ → clean YouTube's compression blocks first (light hqdn3d),
        # resize with high-quality lanczos, then contrast-adaptive sharpening (cas) for crisper faces
        f"[{out}_c]crop={cam_crop[0]}:{cam_crop[1]}:{cam_crop[2]}:{cam_crop[3]},hqdn3d=1.2:1.2:0:0,"
        f"scale={OUT_W}:{top_h}:flags=lanczos+accurate_rnd+full_chroma_int,cas=0.7[{out}_cam]",
        f"[{out}_g]crop={game_w}:{H}:{game_x}:0,scale={OUT_W}:{bottom_h}[{out}_game]",
        f"[{out}_cam][{out}_game]vstack=inputs=2,setsar=1[{out}]",
    ]


def _fit_blur(src: str, out: str) -> list[str]:
    """Whole frame in the middle; behind it a zoomed, blurred, slightly darker copy."""
    return [
        f"[{src}]split=2[{out}_bgi][{out}_fgi]",
        # Blur on a small copy then scale up: looks the same, ~20x cheaper than blurring at full size
        f"[{out}_bgi]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
        f"boxblur=12:2,eq=brightness=-0.08,scale={OUT_W}:{OUT_H}[{out}_bg]",
        f"[{out}_fgi]scale={OUT_W}:-2[{out}_fg]",
        f"[{out}_bg][{out}_fg]overlay=(W-w)/2:(H-h)/2,setsar=1[{out}]",
    ]
