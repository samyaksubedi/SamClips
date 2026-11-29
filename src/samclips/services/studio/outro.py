"""
studio/outro.py — the animated template outro ("Follow for more" end card) as a short .mp4.

Every frame is drawn with Pillow and piped straight into ffmpeg (no temp image files):
    0 → anim_sec          the picture grows in with a soft overshoot and fades in
    a bit later           the text slides up and fades in
    then                  everything holds still until the outro ends
Easing is a CSS-style cubic-bezier curve, so the motion looks like a web animation.
"""

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from samclips.core import ffmpeg
from samclips.services.studio.geometry import Plan
from samclips.services.studio.overlays import _avatar, _wrap, font, rgb, round_mask
from samclips.services.studio.schemas import Project

FPS = 30


def bezier(x1: float, y1: float, x2: float, y2: float):  # noqa: ANN201 - returns an easing function
    """CSS cubic-bezier(x1, y1, x2, y2) easing: progress 0–1 in → eased value out."""

    def sample(a1: float, a2: float, t: float) -> float:
        # One coordinate of the bezier curve at parameter t (end points are 0 and 1)
        return 3 * a1 * t * (1 - t) ** 2 + 3 * a2 * t * t * (1 - t) + t**3

    def ease(p: float) -> float:
        if p <= 0:
            return 0.0
        if p >= 1:
            return 1.0
        # Find t where x(t) = p by bisection (x is monotonic for valid easing curves)
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if sample(x1, x2, mid) < p:
                lo = mid
            else:
                hi = mid
        return sample(y1, y2, (lo + hi) / 2)

    return ease


# "Back out": overshoots a little, then settles — nice for the picture popping in
_POP = bezier(0.34, 1.56, 0.64, 1.0)
# Smooth ease-out for the text
_SLIDE = bezier(0.22, 1.0, 0.36, 1.0)


def _logo(project: Project, media_dir: Path, d: int) -> Image.Image:
    """The outro picture: own upload (rounded as set), else the card avatar / initial circle."""
    o = project.outro
    path = media_dir / o.logo if o.logo else None
    if path is not None and path.is_file():
        pic = Image.open(path).convert("RGBA")
        side = min(pic.size)
        pic = pic.crop(
            ((pic.width - side) // 2, (pic.height - side) // 2, (pic.width + side) // 2, (pic.height + side) // 2)
        )
        pic = pic.resize((d, d), Image.LANCZOS)
        pic.putalpha(round_mask(d, d, int(d * o.logo_radius)))
        return pic
    return _avatar(project, media_dir, d)


def render_template_outro(project: Project, plan: Plan, media_dir: Path, out: Path) -> Path:
    """Draw the animated outro at the canvas size and save it as an .mp4 (no sound)."""
    o = project.outro
    W, H, s = plan.width, plan.height, plan.scale
    bg = rgb(o.bg, (255, 255, 255))
    text_col = (*rgb(o.text_color, (17, 17, 17)), 255)
    d = int(300 * s)
    logo = _logo(project, media_dir, d)
    tf = font("Inter", int(64 * s), True)
    lines = _wrap(o.text, tf, W * 0.84)
    frames = max(1, int(o.duration * FPS))

    # ffmpeg reads raw RGB frames from stdin and encodes them like every other clip
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        *ffmpeg.video_encoder_args(), "-pix_fmt", "yuv420p", str(out),
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for n in range(frames):
            t = n / FPS
            frame = Image.new("RGBA", (W, H), (*bg, 255))
            # --- Picture: grows from 60% to 100% (with overshoot) and fades in ---
            p = _POP(min(1.0, t / o.anim_sec))
            size = max(2, int(d * (0.6 + 0.4 * p)))
            pic = logo.resize((size, size), Image.LANCZOS)
            alpha = min(1.0, t / (o.anim_sec * 0.6))
            pic.putalpha(pic.getchannel("A").point(lambda a, k=alpha: int(a * k)))
            cy = H * 0.42
            frame.alpha_composite(pic, (int((W - size) / 2), int(cy - size / 2)))
            # --- Text: starts a little later, slides up 40 px and fades in ---
            delay = o.anim_sec * 0.35
            q = _SLIDE(min(1.0, max(0.0, (t - delay) / o.anim_sec)))
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            ty = cy + d / 2 + 60 * s + (1 - q) * 40 * s
            for line in lines:
                lw = tf.getlength(line)
                draw.text(((W - lw) / 2, ty), line, font=tf, fill=(*text_col[:3], int(255 * q)))
                ty += 78 * s
            frame = Image.alpha_composite(frame, layer)
            proc.stdin.write(frame.convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        if proc.wait() != 0:
            raise ffmpeg.FFmpegError(f"Outro render failed: {err[-800:]}")
    finally:
        if proc.poll() is None:
            proc.kill()
    return out
