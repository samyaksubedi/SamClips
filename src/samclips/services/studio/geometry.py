"""
studio/geometry.py — where every piece of the video goes on the canvas.

`plan(project)` is the ONE place that turns the project's settings into pixel rectangles:
    canvas      output size (aspect ratio + resolution)
    tiles       each crop window on the source → the rectangle it fills on the canvas
    content     the area the video may use (inside the padding, or a card's video window)
The editor's live preview draws the same tiles the export renders, so preview = export.

Sizes in the project (font sizes, radius, padding) are "px at 1080": they are multiplied by
`scale` = canvas short side / 1080, so a 4K export looks exactly like the 1080p one.
"""

from dataclasses import asdict, dataclass, field

from samclips.services.studio.schemas import Project

# Aspect ratio name → (width, height) proportions
ASPECTS = {"9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5), "16:9": (16, 9), "4:3": (4, 3)}

# Card kind → video window on the canvas as fractions (x, y, w, h) of a 9:16 canvas.
# The card picture (studio/overlays.py) is drawn around this window.
CARD_WINDOWS = {
    "post": (0.06, 0.30, 0.88, 0.50),  # header + post text above, video below
    "comment": (0.0, 0.36, 1.0, 0.64),  # comment bubble on top, video fills the rest
    "podcast": (0.0, 0.0, 1.0, 0.80),  # video on top, show bar below
    "news": (0.0, 0.0, 1.0, 0.78),  # video on top, breaking-news bar below
    "quote": (0.08, 0.40, 0.84, 0.42),  # quote text above a framed video
    "terminal": (0.06, 0.34, 0.88, 0.50),  # terminal window header, video inside
    "insight": (0.06, 0.24, 0.88, 0.56),  # title strip above, video, note below
    "notification": (0.0, 0.0, 1.0, 1.0),  # full video, phone notification floats on top
}


@dataclass
class Rect:
    """A rectangle in canvas pixels."""

    x: int
    y: int
    w: int
    h: int


@dataclass
class Tile:
    """One crop of the source (sx, sy, sw, sh in source pixels) drawn into `rect` on the canvas."""

    crop: tuple[int, int, int, int]
    rect: Rect
    radius: int = 0


@dataclass
class Plan:
    """Everything the preview and the export need to place the video."""

    width: int
    height: int
    scale: float
    content: Rect
    tiles: list[Tile] = field(default_factory=list)
    # True when something must be drawn behind the tiles (backdrop or card)
    needs_background: bool = False

    def to_dict(self) -> dict:
        """JSON-ready form for the editor."""
        return asdict(self)


def even(v: float) -> int:
    """Round to the nearest even integer (video sizes must be even), at least 2."""
    return max(2, int(round(v / 2)) * 2)


def canvas_size(project: Project) -> tuple[int, int]:
    """Output size from the aspect ratio and the export resolution (= the SHORT side)."""
    aw, ah = ASPECTS[project.framing.aspect]
    res = project.export.resolution
    if res == "source":
        # Match the source's short side (at least 480, so tiny sources still look OK)
        short = max(480, min(project.source.width or 1080, project.source.height or 1920))
    else:
        short = int(res)
    # The short side of the canvas gets `short` pixels, the long side follows the aspect ratio
    if aw <= ah:
        return even(short), even(short * ah / aw)
    return even(short * aw / ah), even(short)


def crop_for(
    box_x: float, box_y: float, box_w: float, src_w: int, src_h: int, aspect: float
) -> tuple[int, int, int, int]:
    """
    Source crop for a crop box (fractions) that must have the shape `aspect` (w / h).
    The box's width decides; if the height then doesn't fit, the height decides instead.
    """
    sw = box_w * src_w
    sh = sw / aspect
    if sh > src_h:
        sh = src_h
        sw = sh * aspect
    if sw > src_w:
        sw = src_w
        sh = sw / aspect
    # Keep the window inside the frame
    sx = min(max(0.0, box_x * src_w), src_w - sw)
    sy = min(max(0.0, box_y * src_h), src_h - sh)
    return even(sx) if sx >= 2 else 0, even(sy) if sy >= 2 else 0, even(sw), even(sh)


def _clamp_crop(c: tuple[int, int, int, int], src_w: int, src_h: int) -> tuple[int, int, int, int]:
    """Rounding to even numbers may push a crop 1–2 px past the frame edge → pull it back in."""
    sx, sy, sw, sh = c
    sw, sh = min(sw, src_w - src_w % 2), min(sh, src_h - src_h % 2)
    return min(sx, src_w - sw), min(sy, src_h - sh), sw, sh


def plan(project: Project) -> Plan:
    """Compute the canvas, the video area and every tile for this project."""
    W, H = canvas_size(project)
    scale = min(W, H) / 1080
    f = project.framing
    src_w, src_h = project.source.width or 1920, project.source.height or 1080
    radius = int(project.frame.radius * scale)

    # --- The area the video may use: a card's window, or the canvas minus the padding ---
    if project.card.kind != "none":
        fx, fy, fw, fh = CARD_WINDOWS[project.card.kind]
        content = Rect(even(fx * W) if fx else 0, even(fy * H) if fy else 0, even(fw * W), even(fh * H))
    else:
        pad = even(project.frame.padding * scale) if project.frame.padding else 0
        content = Rect(pad, pad, even(W - 2 * pad), even(H - 2 * pad))
    needs_background = project.card.kind != "none" or content.w < W or content.h < H

    tiles: list[Tile] = []
    if f.layout == "centered":
        # Whole picture, `scale` × the content width, centred on (pos_x, pos_y) of the content area
        tw = even(content.w * f.scale)
        th = even(tw * src_h / src_w)
        cx = content.x + f.pos_x * content.w
        cy = content.y + f.pos_y * content.h
        tiles.append(Tile((0, 0, even(src_w), even(src_h)), Rect(int(cx - tw / 2), int(cy - th / 2), tw, th), radius))
        needs_background = True
    else:
        # Solo / split / trio: the content area is cut into 1–3 stacked bands
        if f.layout == "solo":
            heights = [content.h]
        elif f.layout == "split":
            top = even(content.h * f.split_ratio)
            heights = [top, content.h - top]
        else:
            third = even(content.h / 3)
            heights = [third, third, content.h - 2 * third]
        y = content.y
        for i, h in enumerate(heights):
            box = f.crops[i] if i < len(f.crops) else f.crops[-1]
            rect = Rect(content.x, y, content.w, h)
            crop = crop_for(box.x, box.y, box.w, src_w, src_h, rect.w / rect.h)
            tiles.append(Tile(_clamp_crop(crop, src_w, src_h), rect, radius))
            y += h

    return Plan(width=W, height=H, scale=scale, content=content, tiles=tiles, needs_background=needs_background)
