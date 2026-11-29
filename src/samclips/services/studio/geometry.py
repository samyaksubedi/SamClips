"""
studio/geometry.py — where every piece of the video goes on the canvas.

`plan(project)` is the ONE place that turns the project's settings into pixel rectangles:
    canvas      output size (aspect ratio + resolution)
    tiles       each crop window on the source (or a B-roll file) → the rectangle it fills
    content     the area the video may use (inside the padding, or a card's video window)
The editor's live preview draws the same tiles the export renders, so preview = export.
(web/src/lib/studio.ts has a TypeScript copy of this file for instant dragging — keep them equal.)

Layouts
    solo      one tile fills the area
    split     two tiles; arrangement: stack (ratio) · wide_top · wide_bottom · columns · cards
    trio      three tiles; arrangement: stack · wide_top (16:9 + 2 columns) · wide_bottom
    quad      2×2 grid
    pip       tile 1 fills the area, tile 2 floats in a circle / rounded / square window
    centered  the whole picture, scaled and moved freely on a backdrop

Sizes in the project (font sizes, radius, padding, gap) are "px at 1080": they are multiplied by
`scale` = canvas short side / 1080, so a 4K export looks exactly like the 1080p one.
"""

from dataclasses import asdict, dataclass, field

from samclips.services.studio.schemas import Project

# Aspect ratio name → (width, height) proportions
ASPECTS = {"9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5), "16:9": (16, 9), "4:3": (4, 3)}

# Card kind → video window on the canvas as fractions (x, y, w, h).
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
    "poll": (0.0, 0.0, 1.0, 0.56),  # video on top, poll card below
    "story_reply": (0.07, 0.10, 0.86, 0.62),  # story-shaped video, reply bubble below
    "yt_reaction": (0.0, 0.26, 1.0, 0.46),  # video-site header above, comments below
    "tiktok_hook": (0.0, 0.0, 1.0, 1.0),  # full video, big hook text on top
    "chat": (0.0, 0.44, 1.0, 0.56),  # chat bubbles above, video below
    "reddit": (0.05, 0.30, 0.90, 0.52),  # forum post header + title above the video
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
    """
    One piece of picture: `crop` (sx, sy, sw, sh in source pixels) of the main video — or, when
    `media` is set, a B-roll file scaled to cover — drawn into `rect` on the canvas.
    """

    crop: tuple[int, int, int, int]
    rect: Rect
    radius: int = 0
    slot: int = 0  # which crop box / slot this tile uses
    media: str = ""  # B-roll media file name ("" = the main video)
    border: int = 0  # coloured ring around the tile (picture-in-picture)
    border_color: str = "#FFFFFF"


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
    fps: int = 30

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


def output_fps(project: Project) -> int:
    """Export frame rate: 30, 60, or the source's own (rounded, at most 60)."""
    choice = project.export.fps
    if choice == "source":
        return max(24, min(60, round(project.source.fps or 30)))
    return int(choice)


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


def _rects(project: Project, content: Rect, scale: float) -> list[Rect]:
    """The tile rectangles of a split / trio / quad / solo layout inside `content`."""
    f = project.framing
    gap = even(f.gap * scale) if f.gap else 0
    x, y, w, h = content.x, content.y, content.w, content.h

    def rows(heights: list[float], top: float = y) -> list[Rect]:
        """Full-width bands from `top`, separated by the gap."""
        out, cur = [], top
        for hh in heights:
            out.append(Rect(x, int(cur), w, even(hh)))
            cur += hh + gap
        return out

    if f.layout == "solo":
        return [Rect(x, y, w, h)]
    if f.layout == "quad":
        cw, ch = even((w - gap) / 2), even((h - gap) / 2)
        return [
            Rect(x, y, cw, ch),
            Rect(x + cw + gap, y, cw, ch),
            Rect(x, y + ch + gap, cw, ch),
            Rect(x + cw + gap, y + ch + gap, cw, ch),
        ]
    wide = min(h * 0.6, w * 9 / 16)  # a 16:9 band (never more than 60% of the height)
    if f.layout == "split":
        if f.arrangement == "wide_top":
            return rows([wide, h - wide - gap])
        if f.arrangement == "wide_bottom":
            return rows([h - wide - gap, wide])
        if f.arrangement == "columns":
            cw = even((w - gap) / 2)
            return [Rect(x, y, cw, h), Rect(x + cw + gap, y, cw, h)]
        if f.arrangement == "cards":
            # Two 16:9 cards (92% wide) centred on the backdrop with the gap (at least 24 px) between
            cw = even(w * 0.92)
            ch = even(min(cw * 9 / 16, (h - max(gap, 24)) / 2))
            g = max(gap, even(24 * scale))
            top = y + (h - 2 * ch - g) / 2
            cx = x + (w - cw) // 2
            return [Rect(cx, int(top), cw, ch), Rect(cx, int(top + ch + g), cw, ch)]
        top = (h - gap) * f.split_ratio
        return rows([top, h - gap - top])
    # trio
    if f.arrangement in ("wide_top", "wide_bottom"):
        cw = even((w - gap) / 2)
        rest = even(h - wide - gap)
        if f.arrangement == "wide_top":
            band = Rect(x, y, w, even(wide))
            ry = y + even(wide) + gap
            return [band, Rect(x, ry, cw, rest), Rect(x + cw + gap, ry, cw, rest)]
        band = Rect(x, y + rest + gap, w, even(wide))
        return [Rect(x, y, cw, rest), Rect(x + cw + gap, y, cw, rest), band]
    third = (h - 2 * gap) / 3
    return rows([third, third, h - 2 * gap - 2 * third])


def plan(project: Project) -> Plan:
    """Compute the canvas, the video area and every tile for this project."""
    W, H = canvas_size(project)
    scale = min(W, H) / 1080
    f = project.framing
    src_w, src_h = project.source.width or 1920, project.source.height or 1080
    radius = int(project.frame.radius * scale)
    card = project.card

    # --- The area the video may use: a card's window (frame mode), or the canvas minus padding ---
    if card.kind != "none" and card.mode == "frame":
        fx, fy, fw, fh = CARD_WINDOWS[card.kind]
        content = Rect(even(fx * W) if fx else 0, even(fy * H) if fy else 0, even(fw * W), even(fh * H))
    else:
        pad = even(project.frame.padding * scale) if project.frame.padding else 0
        content = Rect(pad, pad, even(W - 2 * pad), even(H - 2 * pad))
    needs_background = (card.kind != "none" and card.mode == "frame") or content.w < W or content.h < H
    if f.gap or (f.layout == "split" and f.arrangement == "cards"):
        needs_background = True

    def make(rect: Rect, i: int, rad: int) -> Tile:
        """A tile for slot i: B-roll file or a crop of the main video in the tile's shape."""
        slot = f.slots[i] if i < len(f.slots) else None
        if slot is not None and slot.kind == "media" and slot.media:
            return Tile((0, 0, 0, 0), rect, rad, slot=i, media=slot.media)
        box = f.crops[i] if i < len(f.crops) else f.crops[-1]
        crop = crop_for(box.x, box.y, box.w, src_w, src_h, rect.w / max(1, rect.h))
        return Tile(_clamp_crop(crop, src_w, src_h), rect, rad, slot=i)

    tiles: list[Tile] = []
    if f.layout == "centered":
        # Whole picture, `scale` × the content width, centred on (pos_x, pos_y) of the content area
        tw = even(content.w * f.scale)
        th = even(tw * src_h / src_w)
        cx = content.x + f.pos_x * content.w
        cy = content.y + f.pos_y * content.h
        rect = Rect(int(cx - tw / 2), int(cy - th / 2), tw, th)
        slot = f.slots[0] if f.slots else None
        if slot is not None and slot.kind == "media" and slot.media:
            tiles.append(Tile((0, 0, 0, 0), rect, radius, slot=0, media=slot.media))
        else:
            tiles.append(Tile((0, 0, even(src_w), even(src_h)), rect, radius))
        needs_background = True
    elif f.layout == "pip":
        # Main tile fills the area; the second floats in a window of the chosen shape
        tiles.append(make(content, 0, radius))
        p = f.pip
        pw = even(W * p.size)
        ph = pw if p.shape == "circle" else even(pw / p.aspect)
        rect = Rect(int(p.x * W - pw / 2), int(p.y * H - ph / 2), pw, ph)
        rad = pw // 2 if p.shape == "circle" else (int(pw * 0.16) if p.shape == "rounded" else 0)
        pip_tile = make(rect, 1, rad)
        pip_tile.border, pip_tile.border_color = int(p.border * scale), p.border_color
        tiles.append(pip_tile)
    else:
        for i, rect in enumerate(_rects(project, content, scale)):
            tiles.append(make(rect, i, radius))

    return Plan(
        width=W, height=H, scale=scale, content=content, tiles=tiles,
        needs_background=needs_background, fps=output_fps(project),
    )  # fmt: skip
