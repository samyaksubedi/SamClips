"""
studio/overlays.py — still pictures drawn with Pillow and laid over / under the video.

    background_image()  solid colour, gradient or own picture (blurred / dimmed) behind the video
    card_layers()       whole-video template: the card behind the video (+ parts drawn on top)
    headline_image()    the hook text with per-word styles and rounded boxes
    watermark_image()   handle with a platform badge (or own logo) + second watermark
    round_mask()        rounded-corner mask for one video tile

Each function returns a full-canvas RGBA image (or None when there is nothing to draw). The
editor preview shows these SAME pictures, so the preview always matches the export.
"""

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from samclips.services.render import assets
from samclips.services.studio import emoji
from samclips.services.studio.geometry import Plan, Rect
from samclips.services.studio.schemas import Casing, Headline, Project

# --------------------------------------------------------------------------- colours + fonts


def rgb(hex_color: str, default: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    """'#RRGGBB' / 'RGB' → (r, g, b); a bad value gives `default` instead of crashing."""
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        return default
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgba(hex_color: str, opacity: float = 1.0) -> tuple[int, int, int, int]:
    """Colour + opacity (0–1) → (r, g, b, a)."""
    return (*rgb(hex_color), int(max(0.0, min(1.0, opacity)) * 255))


@lru_cache(maxsize=64)
def font(family: str, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """
    Load a font at `size` px. Bundled Google fonts first (variable fonts set to bold weight
    when asked), then Windows' Segoe UI / Arial, then Pillow's built-in font.
    """
    size = max(6, int(size))
    path = assets.font_file(family)
    if path is not None:
        f = ImageFont.truetype(str(path), size)
        # Variable fonts (Inter, Montserrat, JetBrains Mono): pick the weight on the "wght" axis
        try:
            axes = f.get_variation_axes()
            f.set_variation_by_axes(
                [700 if (bold and a.get("name") in (b"Weight", "Weight")) else a["default"] for a in axes]
            )
        except (OSError, AttributeError, KeyError):
            pass  # not a variable font → nothing to set
        return f
    # Fallback: Windows system fonts
    for name in ("segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def apply_casing(text: str, casing: Casing) -> str:
    """Change letter case the same way the editor preview does."""
    if casing == "upper":
        return text.upper()
    if casing == "lower":
        return text.lower()
    if casing == "title":
        return re.sub(r"\b(\w)(\w*)", lambda m: m.group(1).upper() + m.group(2).lower(), text)
    if casing == "camel":
        # camel = every word starts upper-case, the rest is kept as typed
        return re.sub(r"\b(\w)", lambda m: m.group(1).upper(), text)
    if casing == "sentence":
        low = text.lower()
        return re.sub(r"(^\s*|[.!?]\s+)(\w)", lambda m: m.group(1) + m.group(2).upper(), low)
    return text


def _canvas(plan: Plan) -> Image.Image:
    """A transparent full-canvas picture."""
    return Image.new("RGBA", (plan.width, plan.height), (0, 0, 0, 0))


class EmojiDraw:
    """
    ImageDraw that also draws 3D emoji: text() splits off emoji and pastes their pictures
    (sized to the font) instead of letting the font draw an empty box. Every other drawing
    call goes straight to Pillow's ImageDraw.
    """

    def __init__(self, img: Image.Image) -> None:
        self.img = img
        self._draw = ImageDraw.Draw(img)

    def __getattr__(self, name: str):  # noqa: ANN204 - forwards rectangle(), ellipse(), …
        return getattr(self._draw, name)

    def text(self, xy, text: str, font=None, fill=None, **kw) -> None:  # noqa: ANN001
        """Draw text; emoji become pictures. A see-through fill (a shadow copy) skips the emoji."""
        x, y = xy
        size = getattr(font, "size", 20)
        see_through = isinstance(fill, tuple) and len(fill) == 4 and fill[3] < 255
        for is_emo, piece in emoji.split(text):
            if not is_emo:
                self._draw.text((x, y), piece, font=font, fill=fill, **kw)
                x += font.getlength(piece) if font else 0
                continue
            pic = None if see_through else emoji.image(piece, int(size * 1.08))
            if pic is not None:
                self.img.alpha_composite(pic, (int(x), int(y + size * 0.04)))
            x += size * 1.15


def text_len(f: ImageFont.FreeTypeFont, text: str) -> float:
    """Width of text in pixels, counting each emoji as a picture 1.15 × the font size wide."""
    return sum(f.size * 1.15 if is_emo else f.getlength(piece) for is_emo, piece in emoji.split(text))


def _rounded(draw: ImageDraw.ImageDraw, box: tuple[float, float, float, float], radius: float, fill) -> None:  # noqa: ANN001
    """Rounded rectangle (radius clipped so it never exceeds half the box)."""
    x0, y0, x1, y1 = box
    r = max(0, min(radius, (x1 - x0) / 2, (y1 - y0) / 2))
    draw.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=fill)


# --------------------------------------------------------------------------- masks + backgrounds


def round_mask(w: int, h: int, radius: int) -> Image.Image:
    """Grey-scale mask (white = visible) with smooth rounded corners (drawn 4x larger, then shrunk)."""
    big = Image.new("L", (w * 4, h * 4), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius=radius * 4, fill=255)
    return big.resize((w, h), Image.LANCZOS)


def gradient_image(w: int, h: int, start: str, end: str, flow: str) -> Image.Image:
    """Two-colour gradient. Drawn small (256 px) and scaled up: smooth and fast."""
    a, b = rgb(start), rgb(end)
    n = 256
    small = Image.new("RGB", (n, n))
    px = small.load()
    for y in range(n):
        for x in range(n):
            # How far along the gradient this pixel is (0 = start colour, 1 = end colour)
            if flow == "horizontal":
                t = x / (n - 1)
            elif flow == "diagonal":
                t = (x + y) / (2 * (n - 1))
            elif flow == "radial":
                t = min(1.0, math.hypot(x - n / 2, y - n / 2) / (n / 2 * 1.2))
            else:
                t = y / (n - 1)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return small.resize((w, h), Image.BICUBIC)


def background_image(project: Project, plan: Plan, media_dir: Path) -> Image.Image | None:
    """
    The still picture behind the video (None = nothing still: no background needed, or a
    blurred copy of the video itself, which ffmpeg makes because it moves).
    """
    b = project.backdrop
    W, H = plan.width, plan.height
    framed_card = project.card.kind != "none" and project.card.mode == "frame"
    if not plan.needs_background or framed_card or b.kind == "blur":
        return None
    if b.kind == "black":
        return Image.new("RGB", (W, H), (0, 0, 0))
    if b.kind == "color":
        return Image.new("RGB", (W, H), rgb(b.color, (18, 18, 24)))
    if b.kind == "gradient":
        return gradient_image(W, H, b.gradient.start, b.gradient.end, b.gradient.flow)
    # Own picture: cover the canvas (crop the overflow), then blur / darken it as asked
    path = media_dir / b.image
    if not b.image or not path.is_file():
        return Image.new("RGB", (W, H), rgb(b.color, (18, 18, 24)))
    img = Image.open(path).convert("RGB")
    ratio = max(W / img.width, H / img.height)
    img = img.resize((max(W, int(img.width * ratio)), max(H, int(img.height * ratio))), Image.LANCZOS)
    left, top = (img.width - W) // 2, (img.height - H) // 2
    img = img.crop((left, top, left + W, top + H))
    if b.image_blur:
        img = img.filter(ImageFilter.GaussianBlur(b.image_blur * plan.scale))
    if b.image_dim:
        img = Image.blend(img, Image.new("RGB", (W, H), (0, 0, 0)), b.image_dim)
    return img


# --------------------------------------------------------------------------- rich text


@dataclass
class _Word:
    """One word with its own style (from the inline tags)."""

    text: str
    color: str
    bold: bool
    scale: float
    family: str
    glue: bool = False  # True = no space before it (a tag started in the middle of a word)


_TAG = re.compile(r"\[(/?)(c|color|b|bold|s|size|f|font)(?:=([^\]]+))?\]", re.IGNORECASE)


def parse_rich(text: str, base: Headline) -> list[_Word | None]:
    """
    Split headline text into styled words. Tags: [c=#hex] [b] [s=130] [f=Font] and their
    closing forms. A None entry = a line break the user typed.
    """
    # Style stack: each opening tag pushes, each closing tag pops its kind
    color, bold, scale, family = [base.color], [base.bold], [1.0], [base.font]
    words: list[_Word | None] = []
    pos = 0
    pieces: list[tuple[str, str]] = []  # ("text", value) or ("tag", raw)
    for m in _TAG.finditer(text):
        pieces.append(("text", text[pos : m.start()]))
        pieces.append(("tag", m.group(0)))
        pos = m.end()
    pieces.append(("text", text[pos:]))
    # Did the text before the current tag end in the middle of a word? (then the next piece sticks to it)
    ends_mid_word = False
    for kind, value in pieces:
        if kind == "tag":
            m = _TAG.fullmatch(value)
            closing, name, arg = m.group(1) == "/", m.group(2).lower()[0], m.group(3)
            stack = {"c": color, "b": bold, "s": scale, "f": family}[name]
            if closing:
                if len(stack) > 1:
                    stack.pop()
            elif name == "c":
                stack.append(arg or base.color)
            elif name == "b":
                stack.append(True)
            elif name == "s":
                # Size is a percent of the base size ([s=130] = 30% bigger)
                try:
                    stack.append(max(0.3, min(3.0, float(arg or 100) / 100)))
                except ValueError:
                    stack.append(1.0)
            elif name == "f":
                stack.append(arg or base.font)
            continue
        # Plain text: casing, then split into words (keeping typed line breaks)
        if not value:
            continue
        glue_first = ends_mid_word and not value[0].isspace()
        for li, line in enumerate(apply_casing(value, base.casing).split("\n")):
            if li > 0:
                words.append(None)
            for wi, w in enumerate(line.split()):
                glue = glue_first and li == 0 and wi == 0
                words.append(_Word(w, color[-1], bold[-1], scale[-1], family[-1], glue=glue))
        ends_mid_word = not value[-1].isspace()
    return words


def plain_text(text: str) -> str:
    """Headline text without its style tags (for captions, titles, the editor's track label)."""
    return _TAG.sub("", text)


# --------------------------------------------------------------------------- headline


def headline_image(project: Project, plan: Plan) -> tuple[Image.Image | None, Rect | None]:
    """Draw the headline; also returns its box on the canvas (for the overlap warning)."""
    return text_image(project.headline, plan)


def text_image(h: Headline, plan: Plan) -> tuple[Image.Image | None, Rect | None]:
    """Draw one text block (the headline or a text-track block) + its box on the canvas."""
    if not plain_text(h.text).strip():
        return None, None
    s = plan.scale
    words = parse_rich(h.text, h)
    max_w = plan.width * h.width_pct / 100
    base_size = h.size * s
    space = base_size * 0.28

    # --- Wrap words into lines that fit the wrap width ---
    # Each entry: (word, its font, its width, gap before it); glued pieces never start a new line
    lines: list[list[tuple[_Word, ImageFont.FreeTypeFont, float, float]]] = [[]]
    line_w = 0.0
    for w in words:
        if w is None:
            lines.append([])
            line_w = 0.0
            continue
        f = font(w.family, int(base_size * w.scale), w.bold)
        ww = text_len(f, w.text)
        gap = 0.0 if (w.glue or not lines[-1]) else space
        if lines[-1] and not w.glue and line_w + gap + ww > max_w:
            lines.append([])
            line_w, gap = 0.0, 0.0
        lines[-1].append((w, f, ww, gap))
        line_w += gap + ww
    lines = [ln for ln in lines if ln]

    # --- Measure each line (width = words + gaps, height = biggest word) ---
    metrics = []
    for ln in lines:
        width = sum(ww + gap for _w, _f, ww, gap in ln)
        height = max(f.size for _w, f, _ww, _g in ln) * h.line_spacing
        metrics.append((width, height))
    block_w = max(m[0] for m in metrics)
    block_h = sum(m[1] for m in metrics)
    cy = plan.height * h.y_pct / 100
    top = cy - block_h / 2

    img = _canvas(plan)
    draw = EmojiDraw(img)
    pad_x, pad_y = h.banner.pad_x * s, h.banner.pad_y * s
    radius = h.banner.radius * s
    box_fill = rgba(h.banner.color, h.banner.opacity)

    def line_x(width: float) -> float:
        """Left edge of a line for the chosen alignment."""
        if h.align == "left":
            return (plan.width - max_w) / 2
        if h.align == "right":
            return (plan.width + max_w) / 2 - width
        return (plan.width - width) / 2

    # --- Boxes behind the text ---
    if h.banner.style == "full":
        _rounded(draw, (0, top - pad_y, plan.width, top + block_h + pad_y), 0, box_fill)
    elif h.banner.style == "fitted":
        bx = line_x(block_w) if h.align != "center" else (plan.width - block_w) / 2
        _rounded(draw, (bx - pad_x, top - pad_y, bx + block_w + pad_x, top + block_h + pad_y), radius, box_fill)
    elif h.banner.style == "per_line":
        y = top
        for width, height in metrics:
            x = line_x(width)
            _rounded(draw, (x - pad_x, y - pad_y / 2, x + width + pad_x, y + height + pad_y / 2), radius, box_fill)
            y += height

    # --- Shadow layer (drawn separately so it can be blurred) ---
    if h.shadow.on:
        shadow = _canvas(plan)
        sd = EmojiDraw(shadow)
        _draw_lines(sd, lines, metrics, top, line_x, h, s, shadow_color=rgba(h.shadow.color, h.shadow.opacity))
        if h.shadow.blur:
            shadow = shadow.filter(ImageFilter.GaussianBlur(h.shadow.blur * s))
        img = Image.alpha_composite(img, shadow)
        draw = EmojiDraw(img)

    # --- The words themselves ---
    _draw_lines(draw, lines, metrics, top, line_x, h, s)
    bx = (plan.width - block_w) / 2
    return img, Rect(int(bx - pad_x), int(top - pad_y), int(block_w + 2 * pad_x), int(block_h + 2 * pad_y))


def _draw_lines(draw, lines, metrics, top, line_x, h: Headline, s: float, shadow_color=None) -> None:  # noqa: ANN001
    """Draw every line of styled words (or their shadow, moved by the shadow offset)."""
    y = top
    for ln, (width, height) in zip(lines, metrics, strict=True):
        x = line_x(width)
        for w, f, ww, gap in ln:
            x += gap  # space before the word (0 for a piece glued to the previous one)
            # Words of different sizes share one baseline (bottom aligned inside the line)
            wy = y + (height - f.size * h.line_spacing) + (f.size * (h.line_spacing - 1)) / 2
            if shadow_color is not None:
                draw.text((x + h.shadow.x * s, wy + h.shadow.y * s), w.text, font=f, fill=shadow_color)
            else:
                stroke = int(h.stroke.width * s) if h.stroke.on else 0
                draw.text(
                    (x, wy), w.text, font=f, fill=rgba(w.color), stroke_width=stroke, stroke_fill=rgba(h.stroke.color)
                )
            x += ww
        y += height


# --------------------------------------------------------------------------- watermark


# Platform → (badge colour, short mark drawn in the badge). Our own simple badges, not logo files.
PLATFORM_BADGES = {
    "youtube": ("#FF0033", "▶"),
    "tiktok": ("#111111", "♪"),
    "instagram": ("#E1306C", "IG"),
    "x": ("#000000", "X"),
    "twitch": ("#9146FF", "T"),
    "kick": ("#53FC18", "K"),
    "facebook": ("#1877F2", "f"),
    "discord": ("#5865F2", "D"),
    "snapchat": ("#FFFC00", "S"),
    "threads": ("#000000", "@"),
    "telegram": ("#229ED9", "➤"),
    "whatsapp": ("#25D366", "W"),
    "reddit": ("#FF4500", "R"),
    "linkedin": ("#0A66C2", "in"),
    "spotify": ("#1DB954", "S"),
    "github": ("#181717", "G"),
}


def watermark_image(project: Project, plan: Plan, media_dir: Path) -> Image.Image | None:
    """Handle + badge (or own logo) and the optional second text watermark."""
    wm = project.watermark
    if not wm.on and not wm.second_on:
        return None
    s = plan.scale
    img = _canvas(plan)
    draw = EmojiDraw(img)
    size = wm.size * s
    if wm.on:
        x, y = plan.width * wm.x_pct / 100, plan.height * wm.y_pct / 100
        logo_path = media_dir / wm.image if wm.image else None
        if logo_path is not None and logo_path.is_file():
            # Own logo: scaled to 2.2× the text size in height
            logo = Image.open(logo_path).convert("RGBA")
            lh = int(size * 2.2)
            logo = logo.resize((max(1, int(logo.width * lh / logo.height)), lh), Image.LANCZOS)
            img.alpha_composite(logo, (int(x), int(y)))
        else:
            # Badge (coloured circle with the platform's mark) + handle text with a soft shadow
            if wm.platform != "none":
                color, mark = PLATFORM_BADGES.get(wm.platform, ("#111111", "•"))
                d = size * 1.35
                draw.ellipse((x, y, x + d, y + d), fill=rgba(color))
                light = sum(rgb(color)) > 600
                mf = font("Inter", int(d * (0.42 if len(mark) > 1 else 0.5)), True)
                mw = mf.getlength(mark)
                draw.text(
                    (x + (d - mw) / 2, y + d * 0.22),
                    mark,
                    font=mf,
                    fill=(0, 0, 0, 255) if light else (255, 255, 255, 255),
                )
                x += d + size * 0.35
            tf = font("Inter", int(size), True)
            draw.text((x + 2 * s, y + size * 0.2 + 2 * s), wm.handle, font=tf, fill=(0, 0, 0, 140))
            draw.text((x, y + size * 0.2), wm.handle, font=tf, fill=(255, 255, 255, 255))
    if wm.second_on and wm.second_text.strip():
        tf = font("Inter", int(size * 0.9), True)
        x2, y2 = plan.width * wm.second_x_pct / 100, plan.height * wm.second_y_pct / 100
        draw.text((x2 + 2 * s, y2 + 2 * s), wm.second_text, font=tf, fill=(0, 0, 0, 140))
        draw.text((x2, y2), wm.second_text, font=tf, fill=(255, 255, 255, 255))
    # Opacity of the whole watermark layer
    if wm.opacity < 1:
        alpha = img.getchannel("A").point(lambda a: int(a * wm.opacity))
        img.putalpha(alpha)
    return img


# --------------------------------------------------------------------------- cards (whole-video templates)


def _wrap(text: str, f: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    """Wrap text into lines that fit `max_w` pixels (emoji counted as pictures)."""
    lines: list[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            test = f"{line} {word}".strip()
            if line and text_len(f, test) > max_w:
                lines.append(line)
                line = word
            else:
                line = test
        lines.append(line)
    return lines


def _avatar(project: Project, media_dir: Path, d: int) -> Image.Image:
    """Round profile picture of size d×d (own upload, or a coloured circle with the initial)."""
    c = project.card
    path = media_dir / c.avatar if c.avatar else None
    if path is not None and path.is_file():
        pic = Image.open(path).convert("RGBA")
        side = min(pic.size)
        pic = pic.crop(
            ((pic.width - side) // 2, (pic.height - side) // 2, (pic.width + side) // 2, (pic.height + side) // 2)
        )
        pic = pic.resize((d, d), Image.LANCZOS)
    else:
        pic = Image.new("RGBA", (d, d), rgba(c.accent))
        f = font("Inter", int(d * 0.45), True)
        initial = (c.name.strip()[:1] or "?").upper()
        ImageDraw.Draw(pic).text(((d - f.getlength(initial)) / 2, d * 0.2), initial, font=f, fill=(255, 255, 255, 255))
    pic.putalpha(Image.composite(pic.getchannel("A"), Image.new("L", (d, d), 0), round_mask(d, d, d // 2)))
    return pic


def _tick(draw: ImageDraw.ImageDraw, x: float, y: float, d: float) -> None:
    """Blue verified tick: circle with a white check mark."""
    draw.ellipse((x, y, x + d, y + d), fill=(29, 155, 240, 255))
    draw.line(
        [(x + d * 0.28, y + d * 0.52), (x + d * 0.44, y + d * 0.68), (x + d * 0.74, y + d * 0.34)],
        fill="white",
        width=max(2, int(d * 0.12)),
    )


def _options(c) -> list[tuple[str, int]]:  # noqa: ANN001
    """Poll answers from "text|percent" lines (percent missing → shared equally)."""
    out = []
    for line in c.options:
        text, _, pct = line.partition("|")
        try:
            out.append((text.strip(), int(float(pct))))
        except ValueError:
            out.append((text.strip(), -1))
    known = [p for _t, p in out if p >= 0]
    rest = max(0, 100 - sum(known))
    missing = sum(1 for _t, p in out if p < 0)
    return [(t, p if p >= 0 else rest // max(1, missing)) for t, p in out if t]


def card_layers(project: Project, plan: Plan, media_dir: Path) -> tuple[Image.Image | None, Image.Image | None]:
    """
    The whole-video template as (behind_video, over_video) pictures.
    Frame mode: behind = the card around the video window; over = parts on top of the video.
    Sticker mode: nothing behind; the card's text part floats over the full video as a small card.
    """
    c = project.card
    if c.kind == "none":
        return None, None
    if c.mode == "sticker":
        return None, _sticker(project, plan, media_dir)
    return _frame_card(project, plan, media_dir)


def _sticker(project: Project, plan: Plan, media_dir: Path) -> Image.Image | None:
    """
    The card as a sticker: draw it as a full frame on a 9:16 canvas, cut out the part with the
    texts (above or below its video window), round its corners and float it over the video.
    """
    from samclips.services.studio.geometry import CARD_WINDOWS
    from samclips.services.studio.geometry import plan as make_plan

    c = project.card
    # Draw the card at the same width on a 9:16 canvas (frame mode)
    tmp = project.model_copy(deep=True)
    tmp.card.mode = "frame"
    tmp.framing.aspect = "9:16"
    tmp_plan = make_plan(tmp)
    back, over = _frame_card(tmp, tmp_plan, media_dir)
    full = back if back is not None else Image.new("RGBA", (tmp_plan.width, tmp_plan.height), (0, 0, 0, 0))
    if over is not None:
        full = Image.alpha_composite(full, over)
    W, H = tmp_plan.width, tmp_plan.height
    fx, fy, fw, fh = CARD_WINDOWS[c.kind]
    win_top, win_bottom = int(fy * H), int((fy + fh) * H)
    if fy >= 0.1:
        region = (0, max(0, int(win_top - 0.30 * H)), W, win_top)  # texts sit above the window
    elif fy + fh <= 0.9:
        region = (0, win_bottom, W, H)  # texts sit below the window
    else:
        # Full-screen cards (notification, hook): their over-video part already is a sticker
        return over.resize((plan.width, int(over.height * plan.width / over.width)), Image.LANCZOS) if over else None
    piece = full.crop(region)
    # Trim the empty card background around the texts (keep a margin), so the sticker hugs its content
    bg_px = piece.getpixel((2, 2))
    diff = ImageChops.difference(piece.convert("RGB"), Image.new("RGB", piece.size, bg_px[:3])).getbbox()
    if diff:
        m = int(40 * tmp_plan.scale)
        piece = piece.crop((0, max(0, diff[1] - m), piece.width, min(piece.height, diff[3] + m)))
    # Scale to the sticker size (90% of the canvas width × the user's scale) and round the corners
    sw = int(plan.width * 0.9 * c.sticker_scale)
    sh = max(2, int(piece.height * sw / piece.width))
    piece = piece.resize((sw, sh), Image.LANCZOS)
    mask = round_mask(sw, sh, int(36 * plan.scale))
    piece.putalpha(Image.composite(piece.getchannel("A"), Image.new("L", (sw, sh), 0), mask))
    out = _canvas(plan)
    x, y = (plan.width - sw) // 2, int(plan.height * c.sticker_y)
    # Soft drop shadow under the sticker
    shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 110))
    shadow.putalpha(mask.point(lambda a: int(a * 0.45)))
    out.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(14 * plan.scale)), (x, y + int(10 * plan.scale)))
    out.alpha_composite(piece, (x, y))
    return out


def _frame_card(project: Project, plan: Plan, media_dir: Path) -> tuple[Image.Image | None, Image.Image | None]:
    """Draw a card in frame mode: (picture behind the video, picture over the video)."""
    c = project.card
    W, H, s = plan.width, plan.height, plan.scale
    win = plan.content
    dark = c.theme == "dark"
    bg = (16, 16, 20) if dark else (247, 247, 249)
    fg = (240, 240, 245) if dark else (17, 17, 20)
    muted = (150, 150, 160) if dark else (110, 110, 120)
    back = Image.new("RGBA", (W, H), (*bg, 255))
    draw = EmojiDraw(back)
    over: Image.Image | None = None
    margin = 0.06 * W
    ink = (17, 17, 20)

    if c.kind == "post":
        # --- Social post: avatar + name + tick + handle, post text, video, small footer line ---
        d = int(112 * s)
        top = win.y - int(0.20 * H)
        back.alpha_composite(_avatar(project, media_dir, d), (int(margin), top))
        nf, hf = font("Inter", int(42 * s), True), font("Inter", int(34 * s))
        nx = margin + d + 24 * s
        draw.text((nx, top + 10 * s), c.name, font=nf, fill=fg)
        if c.verified:
            _tick(draw, nx + text_len(nf, c.name) + 12 * s, top + 16 * s, 38 * s)
        draw.text((nx, top + 62 * s), c.handle, font=hf, fill=muted)
        tf = font("Inter", int(46 * s), True)
        ty = top + d + 34 * s
        for line in _wrap(c.text, tf, W - 2 * margin)[:4]:
            draw.text((margin, ty), line, font=tf, fill=fg)
            ty += 58 * s
        if c.secondary:
            draw.text((margin, win.y + win.h + 26 * s), c.secondary, font=hf, fill=muted)

    elif c.kind == "comment":
        # --- Comment reply: a white speech bubble above the video ---
        bub = (margin, 0.08 * H, W - margin, win.y - 0.04 * H)
        _rounded(draw, bub, 36 * s, (255, 255, 255, 255))
        d = int(92 * s)
        back.alpha_composite(_avatar(project, media_dir, d), (int(bub[0] + 34 * s), int(bub[1] + 34 * s)))
        nf, sf = font("Inter", int(36 * s), True), font("Inter", int(28 * s))
        tx = bub[0] + 34 * s + d + 22 * s
        draw.text((tx, bub[1] + 38 * s), f"Replying to {c.handle}", font=sf, fill=(110, 110, 120))
        draw.text((tx, bub[1] + 76 * s), c.name, font=nf, fill=ink)
        tf = font("Inter", int(40 * s), True)
        ty = bub[1] + 34 * s + d + 24 * s
        for line in _wrap(c.text, tf, bub[2] - bub[0] - 68 * s)[:4]:
            draw.text((bub[0] + 34 * s, ty), line, font=tf, fill=ink)
            ty += 52 * s
        # Small tail under the bubble
        draw.polygon(
            [(bub[0] + 90 * s, bub[3]), (bub[0] + 150 * s, bub[3]), (bub[0] + 100 * s, bub[3] + 34 * s)],
            fill=(255, 255, 255, 255),
        )

    elif c.kind == "podcast":
        # --- Podcast: show bar under the video (accent stripe, show name, episode, topic) ---
        bar_top = win.y + win.h
        draw.rectangle((0, bar_top, W, H), fill=(12, 12, 16, 255))
        draw.rectangle((0, bar_top, W, bar_top + 10 * s), fill=rgba(c.accent))
        nf, sf, tf = font("Inter", int(52 * s), True), font("Inter", int(30 * s), True), font("Inter", int(36 * s))
        draw.text((margin, bar_top + 48 * s), c.name.upper(), font=nf, fill=(255, 255, 255))
        if c.secondary:
            pill_w = text_len(sf, c.secondary) + 36 * s
            _rounded(draw, (margin, bar_top + 124 * s, margin + pill_w, bar_top + 172 * s), 24 * s, rgba(c.accent))
            draw.text((margin + 18 * s, bar_top + 131 * s), c.secondary, font=sf, fill=(255, 255, 255))
        for i, line in enumerate(_wrap(c.text, tf, W - 2 * margin)[:2]):
            draw.text((margin, bar_top + 196 * s + i * 46 * s), line, font=tf, fill=(200, 200, 210))

    elif c.kind == "news":
        # --- Breaking news: red label + LIVE pill, white headline strip, dark ticker ---
        y0 = win.y + win.h
        draw.rectangle((0, y0, W, H), fill=(10, 10, 14, 255))
        lf = font("Inter", int(40 * s), True)
        label = (c.name or "BREAKING NEWS").upper()
        lw = text_len(lf, label) + 48 * s
        draw.rectangle((0, y0 + 30 * s, lw, y0 + 96 * s), fill=rgba(c.accent))
        draw.text((24 * s, y0 + 40 * s), label, font=lf, fill=(255, 255, 255))
        _rounded(draw, (lw + 18 * s, y0 + 40 * s, lw + 128 * s, y0 + 86 * s), 10 * s, (255, 255, 255, 255))
        draw.text((lw + 34 * s, y0 + 44 * s), "LIVE", font=font("Inter", int(32 * s), True), fill=rgba(c.accent))
        draw.rectangle((0, y0 + 110 * s, W, y0 + 250 * s), fill=(255, 255, 255, 255))
        hf = font("Inter", int(48 * s), True)
        for i, line in enumerate(_wrap(c.text.upper(), hf, W - 2 * margin)[:2]):
            draw.text((margin, y0 + 124 * s + i * 58 * s), line, font=hf, fill=(10, 10, 14))
        if c.secondary:
            sf = font("Inter", int(32 * s), True)
            draw.text((margin, y0 + 276 * s), c.secondary.upper(), font=sf, fill=(220, 220, 230))

    elif c.kind == "quote":
        # --- Quote: big accent quote mark, serif quote text, author, framed video below ---
        back = gradient_image(W, H, "#0B0B10", "#1F1F2E", "vertical").convert("RGBA")
        draw = EmojiDraw(back)
        qf = font("Instrument Serif", int(220 * s))
        draw.text((margin, 0.05 * H), "“", font=qf, fill=rgba(c.accent))
        tf = font("Instrument Serif", int(64 * s))
        ty = 0.15 * H
        for line in _wrap(c.text, tf, W - 2 * margin)[:5]:
            draw.text((margin, ty), line, font=tf, fill=(245, 245, 250))
            ty += 76 * s
        if c.secondary:
            af = font("Inter", int(34 * s), True)
            draw.text((margin, min(ty + 20 * s, win.y - 70 * s)), f"— {c.secondary}", font=af, fill=(170, 170, 185))

    elif c.kind == "terminal":
        # --- Terminal: window chrome (3 dots + title), prompt line, output line, video inside ---
        back = Image.new("RGBA", (W, H), (8, 10, 14, 255))
        draw = EmojiDraw(back)
        x0, x1 = win.x - 4 * s, win.x + win.w + 4 * s
        top = win.y - 0.16 * H
        _rounded(draw, (x0, top, x1, win.y + win.h + 4 * s), 22 * s, (22, 26, 34, 255))
        for i, col in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
            cx = x0 + 34 * s + i * 40 * s
            draw.ellipse((cx, top + 26 * s, cx + 24 * s, top + 50 * s), fill=col)
        mf = font("JetBrains Mono", int(30 * s))
        draw.text((x0 + 170 * s, top + 22 * s), c.handle or "~/dev/clip.sh", font=mf, fill=(140, 150, 165))
        pf = font("JetBrains Mono", int(36 * s), True)
        draw.text((x0 + 34 * s, top + 92 * s), f"$ {c.text}", font=pf, fill=(80, 250, 123))
        if c.secondary:
            draw.text((x0 + 34 * s, top + 150 * s), c.secondary, font=mf, fill=(200, 205, 215))

    elif c.kind == "insight":
        # --- Insight: label pill + bold title above the video, small note below ---
        lf = font("Inter", int(30 * s), True)
        label = (c.name or "CREATOR INSIGHTS").upper()
        lw = text_len(lf, label) + 44 * s
        _rounded(draw, (margin, 0.07 * H, margin + lw, 0.07 * H + 58 * s), 29 * s, rgba(c.accent))
        draw.text((margin + 22 * s, 0.07 * H + 11 * s), label, font=lf, fill=(255, 255, 255))
        tf = font("Inter", int(52 * s), True)
        ty = 0.07 * H + 92 * s
        for line in _wrap(c.text, tf, W - 2 * margin)[:3]:
            draw.text((margin, ty), line, font=tf, fill=fg)
            ty += 62 * s
        if c.secondary:
            sf = font("Inter", int(34 * s))
            for i, line in enumerate(_wrap(c.secondary, sf, W - 2 * margin)[:3]):
                draw.text((margin, win.y + win.h + 30 * s + i * 44 * s), line, font=sf, fill=muted)

    elif c.kind == "notification":
        # --- Phone notification floating over a full-screen video ---
        back = Image.new("RGBA", (W, H), (0, 0, 0, 255))
        over = _canvas(plan)
        od = EmojiDraw(over)
        box = (margin * 0.6, 0.06 * H, W - margin * 0.6, 0.06 * H + 200 * s)
        _rounded(od, box, 40 * s, (245, 245, 247, 235) if not dark else (40, 40, 46, 235))
        d = int(84 * s)
        icon = Image.new("RGBA", (d, d), rgba(c.accent))
        icon.putalpha(round_mask(d, d, int(20 * s)))
        over.alpha_composite(icon, (int(box[0] + 28 * s), int(box[1] + 28 * s)))
        tx = box[0] + 28 * s + d + 22 * s
        tcol = ink if not dark else (240, 240, 245)
        od.text((tx, box[1] + 26 * s), c.name, font=font("Inter", int(34 * s), True), fill=tcol)
        od.text((box[2] - 110 * s, box[1] + 28 * s), "now", font=font("Inter", int(28 * s)), fill=(130, 130, 140))
        mf = font("Inter", int(32 * s))
        for i, line in enumerate(_wrap(c.text, mf, box[2] - tx - 30 * s)[:2]):
            od.text((tx, box[1] + 72 * s + i * 42 * s), line, font=mf, fill=tcol)

    elif c.kind == "poll":
        # --- Poll: question + answer bars with percentages under the video ---
        y0 = win.y + win.h
        qf, of = font("Inter", int(46 * s), True), font("Inter", int(38 * s), True)
        ty = y0 + 50 * s
        for line in _wrap(c.text, qf, W - 2 * margin)[:2]:
            draw.text((margin, ty), line, font=qf, fill=fg)
            ty += 56 * s
        ty += 18 * s
        bar_h = 86 * s
        for i, (label, pct) in enumerate(_options(c)[:4]):
            box = (margin, ty, W - margin, ty + bar_h)
            _rounded(draw, box, 22 * s, (40, 40, 48, 255) if dark else (230, 230, 236, 255))
            fill_w = (box[2] - box[0]) * max(0, min(100, pct)) / 100
            if fill_w > 0:
                col = rgba(c.accent) if i == 0 else ((90, 90, 104, 255) if dark else (190, 190, 200, 255))
                _rounded(draw, (box[0], ty, box[0] + max(fill_w, 44 * s), ty + bar_h), 22 * s, col)
            draw.text((box[0] + 28 * s, ty + 20 * s), label, font=of, fill=fg if i else (255, 255, 255))
            pct_text = f"{pct}%"
            draw.text((box[2] - 28 * s - text_len(of, pct_text), ty + 20 * s), pct_text, font=of, fill=fg)
            ty += bar_h + 20 * s

    elif c.kind == "story_reply":
        # --- Story reply: rounded story window, "Replied to your story" + message bubble below ---
        y0 = win.y + win.h + 40 * s
        sf, mf = font("Inter", int(30 * s)), font("Inter", int(40 * s), True)
        draw.text((margin, y0), "Replied to your story", font=sf, fill=muted)
        lines = _wrap(c.text, mf, W * 0.6)[:3]
        bw = max(text_len(mf, ln) for ln in lines) + 64 * s
        bh = len(lines) * 52 * s + 44 * s
        bx = W - margin - bw
        _rounded(draw, (bx, y0 + 50 * s, W - margin, y0 + 50 * s + bh), 40 * s, rgba(c.accent))
        for i, line in enumerate(lines):
            draw.text((bx + 32 * s, y0 + 72 * s + i * 52 * s), line, font=mf, fill=(255, 255, 255))
        d = int(72 * s)
        back.alpha_composite(_avatar(project, media_dir, d), (int(margin), int(y0 + 50 * s + bh - d)))

    elif c.kind == "yt_reaction":
        # --- Video-site reaction: title + channel row above the video, a comment below ---
        tf, nf, sf = font("Inter", int(44 * s), True), font("Inter", int(34 * s), True), font("Inter", int(30 * s))
        ty = win.y - 0.21 * H
        for line in _wrap(c.text, tf, W - 2 * margin)[:2]:
            draw.text((margin, ty), line, font=tf, fill=fg)
            ty += 54 * s
        d = int(70 * s)
        back.alpha_composite(_avatar(project, media_dir, d), (int(margin), int(ty + 14 * s)))
        draw.text((margin + d + 20 * s, ty + 18 * s), c.name, font=nf, fill=fg)
        draw.text((margin + d + 20 * s, ty + 56 * s), c.secondary or "1.2M views · 2 days ago", font=sf, fill=muted)
        # Red subscribe pill on the right
        pill = "Subscribe"
        pw = text_len(nf, pill) + 48 * s
        _rounded(draw, (W - margin - pw, ty + 20 * s, W - margin, ty + 78 * s), 29 * s, (255, 0, 51, 255))
        draw.text((W - margin - pw + 24 * s, ty + 28 * s), pill, font=nf, fill=(255, 255, 255))
        cy = win.y + win.h + 40 * s
        draw.text((margin, cy), f"{c.handle}  ·  Top comment", font=sf, fill=muted)
        for i, line in enumerate(_wrap(c.options[0].split("|")[0] if c.options else "", nf, W - 2 * margin)[:2]):
            draw.text((margin, cy + 46 * s + i * 44 * s), line, font=nf, fill=fg)

    elif c.kind == "tiktok_hook":
        # --- Big hook text over a full-screen video + a "watch till the end" pill ---
        back = Image.new("RGBA", (W, H), (0, 0, 0, 255))
        over = _canvas(plan)
        od = EmojiDraw(over)
        hf = font("Montserrat", int(76 * s), True)
        lines = _wrap(c.text.upper(), hf, W * 0.86)[:3]
        ty = 0.11 * H
        for line in lines:
            lw = text_len(hf, line)
            od.text(
                ((W - lw) / 2, ty),
                line,
                font=hf,
                fill=(255, 255, 255, 255),
                stroke_width=int(8 * s),
                stroke_fill=(0, 0, 0, 255),
            )
            ty += 92 * s
        if c.secondary:
            pf = font("Inter", int(34 * s), True)
            pw = text_len(pf, c.secondary) + 56 * s
            px = (W - pw) / 2
            _rounded(od, (px, ty + 18 * s, px + pw, ty + 84 * s), 33 * s, rgba(c.accent))
            od.text((px + 28 * s, ty + 31 * s), c.secondary, font=pf, fill=(255, 255, 255))

    elif c.kind == "chat":
        # --- Chat: message bubbles above the video ("me: …" right / "them: …" left) ---
        mf = font("Inter", int(38 * s), True)
        ty = 0.06 * H
        for line in c.options[:6]:
            who, _, msg = line.partition(":")
            mine = who.strip().lower() in ("me", "i", "you")
            msg = (msg if _ else line).strip()
            lines = _wrap(msg, mf, W * 0.62)[:3]
            bw = max(text_len(mf, ln) for ln in lines) + 56 * s
            bh = len(lines) * 50 * s + 36 * s
            bx = W - margin - bw if mine else margin
            col = rgba(c.accent) if mine else ((44, 44, 52, 255) if dark else (228, 228, 234, 255))
            _rounded(draw, (bx, ty, bx + bw, ty + bh), 34 * s, col)
            for i, ln in enumerate(lines):
                draw.text((bx + 28 * s, ty + 18 * s + i * 50 * s), ln, font=mf, fill=(255, 255, 255) if mine else fg)
            ty += bh + 18 * s
            if ty > win.y - 60 * s:
                break

    elif c.kind == "reddit":
        # --- Forum post: community + user row, bold title, votes footer ---
        d = int(64 * s)
        top = win.y - int(0.22 * H)
        back.alpha_composite(_avatar(project, media_dir, d), (int(margin), top))
        cf, uf = font("Inter", int(32 * s), True), font("Inter", int(28 * s))
        draw.text((margin + d + 18 * s, top + 2 * s), c.handle or "r/clips", font=cf, fill=fg)
        draw.text((margin + d + 18 * s, top + 38 * s), f"u/{c.name.replace(' ', '')} · 5h", font=uf, fill=muted)
        tf = font("Inter", int(44 * s), True)
        ty = top + d + 30 * s
        for line in _wrap(c.text, tf, W - 2 * margin)[:3]:
            draw.text((margin, ty), line, font=tf, fill=fg)
            ty += 54 * s
        foot = f"▲ {c.secondary or '12.4k'}  ▼     💬 842     ↗ Share"
        draw.text((margin, win.y + win.h + 28 * s), foot, font=cf, fill=muted)

    return back, over
