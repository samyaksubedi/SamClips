"""
notify/boards.py — picture "boards" for the Telegram commands, in the dashboard's look.

    campaigns_board(items)  /campaigns — ranked rows: campaign picture + creator photo, title, pay chips
    creators_board(items)   /creators  — grid of creator photos with their numbers
    live_board(items)       /live      — watchlist rows: streamer photo, platform, Recording / Live / Off

    ┌──────────────────────────────────────────────┐
    │ Top campaigns                                │
    │ Best fit for your niche · Sat 21 Nov 13:05   │
    │ ┌──────────────────────────────────────────┐ │
    │ │ (1)[banner ◯]  Kai Cenat · Content Rew…  │ │
    │ │               Kai Cenat - $10,000 GTA 6… │ │
    │ │               [$10K pool] [$9K left] Fit │ │
    │ └──────────────────────────────────────────┘ │
    │  … up to 5 rows                              │
    └──────────────────────────────────────────────┘

Pictures are the ones already saved by Campaign Scout / avatars.py (nothing is downloaded here).
A missing picture becomes a soft gradient (banners) or initials (people). Each function returns a
temp PNG path; the caller sends it and deletes it.
"""

import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from samclips.services.notify.cards import (
    CHIP,
    GREEN,
    GREEN_BG,
    INK,
    MUTED,
    ORANGE,
    ORANGE_BG,
    PURPLE,
    PURPLE_BG,
    WHITE,
    _fit,
    _font,
)

W = 1080  # board width (px) — Telegram shows photos up to 1280 wide
PAD = 40  # outer margin
GAP = 18  # space between rows / cells
CANVAS = (245, 245, 244)  # light grey page behind the white cards (dashboard background)
RED, RED_BG = (220, 38, 38), (254, 236, 236)


# ---------------------------------------------------------------- what the boards show


@dataclass
class CampaignItem:
    """One /campaigns row."""

    rank: int
    title: str
    subtitle: str  # "Kai Cenat · Content Rewards"
    banner: Path | None
    avatar: Path | None
    avatar_name: str  # for initials when there's no photo
    chips: list[tuple[str, str]] = field(default_factory=list)  # (text, tone) tone: green|purple|orange|grey
    score: float = 0.0


@dataclass
class CreatorItem:
    """One /creators cell."""

    name: str
    avatar: Path | None
    line1: str  # "9 clips · 100% approved"
    line2: str  # "12.4K views"
    chip: tuple[str, str] | None = None  # best campaign, e.g. ("$10K pool", "purple")


@dataclass
class LiveItem:
    """One /live row."""

    name: str
    platform: str
    avatar: Path | None
    status: str  # recording | live | idle | off | error
    detail: str = ""  # "since 18:35 · 58,967 chat msgs · 39 clips"


# ---------------------------------------------------------------- drawing helpers

_TONES = {
    "green": (GREEN, GREEN_BG),
    "purple": (PURPLE, PURPLE_BG),
    "orange": (ORANGE, ORANGE_BG),
    "grey": (INK, CHIP),
    "red": (RED, RED_BG),
}


def _round(img: Image.Image, radius: int) -> tuple[Image.Image, Image.Image]:
    """(image, mask) so the picture is pasted with rounded corners."""
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=radius, fill=255)
    return img, mask


def _picture(path: Path | None, size: tuple[int, int]) -> Image.Image:
    """A saved picture cropped to `size`, or an orange → purple gradient."""
    if path and Path(path).exists():
        try:
            return ImageOps.fit(Image.open(path).convert("RGB"), size)
        except OSError:
            pass
    grad = Image.new("RGB", size)
    d = ImageDraw.Draw(grad)
    for x in range(size[0]):
        t = x / max(1, size[0] - 1)
        d.line(
            [(x, 0), (x, size[1])], fill=tuple(int(a + (b - a) * t) for a, b in zip(ORANGE_BG, PURPLE_BG, strict=True))
        )
    return grad


def _face(path: Path | None, name: str, size: int, ring: int = 6) -> Image.Image:
    """Round photo with a white ring (RGBA); initials on orange when there's no photo."""
    pic = None
    if path and Path(path).exists():
        try:
            pic = ImageOps.fit(Image.open(path).convert("RGB"), (size, size))
        except OSError:
            pic = None
    if pic is None:
        pic = Image.new("RGB", (size, size), ORANGE_BG)
        initials = "".join(w[0] for w in name.replace("@", "").split()[:2]).upper() or "?"
        ImageDraw.Draw(pic).text(
            (size / 2, size / 2), initials, font=_font("bold", size // 2 - 4), fill=ORANGE, anchor="mm"
        )
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size + 2 * ring, size + 2 * ring), (0, 0, 0, 0))
    ImageDraw.Draw(out).ellipse((0, 0, size + 2 * ring - 1, size + 2 * ring - 1), fill=WHITE)
    out.paste(pic, (ring, ring), mask)
    return out


def _chip(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, tone: str, size: int = 24, max_x: int = W) -> int:
    """Rounded pill at (x, y) in a tone; returns the x after it (nothing drawn if it doesn't fit)."""
    fg, bg = _TONES.get(tone, _TONES["grey"])
    f = _font("semibold", size)
    w = int(f.getlength(text)) + size + 8
    if x + w > max_x:
        return x
    h = size + 20
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=bg)
    draw.text((x + w / 2, y + h / 2), text, font=f, fill=fg, anchor="mm")
    return x + w + 10


def _wrap(text: str, font, width: int, lines: int = 2) -> list[str]:  # noqa: ANN001 - Pillow font
    """Break `text` into at most `lines` lines that fit `width` (the last one cut with …)."""
    words, out = text.split(), []
    # Fill every line but the last greedily, word by word
    while words and len(out) < lines - 1:
        cur = words.pop(0)
        while words and font.getlength(f"{cur} {words[0]}") <= width:
            cur += " " + words.pop(0)
        out.append(cur)
    # Whatever is left goes on the last line (cut with … if too long)
    if words:
        out.append(" ".join(words))
    return [_fit(line, font, width) for line in out]


def _header(title: str, subtitle: str, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    """A new board with its title + subtitle drawn; returns (image, draw, y where content starts)."""
    img = Image.new("RGB", (W, height), CANVAS)
    d = ImageDraw.Draw(img)
    # Brand dot + title, like the dashboard's top-left "S" mark
    d.rounded_rectangle((PAD, PAD + 4, PAD + 52, PAD + 56), radius=14, fill=ORANGE)
    d.text((PAD + 26, PAD + 30), "S", font=_font("bold", 32), fill=WHITE, anchor="mm")
    d.text((PAD + 72, PAD + 2), title, font=_font("bold", 44), fill=INK)
    d.text((PAD + 72, PAD + 58), subtitle, font=_font("regular", 26), fill=MUTED)
    return img, d, PAD + 116


def _save(img: Image.Image, name: str) -> Path:
    out = Path(tempfile.gettempdir()) / f"samclips_{name}_{int(time.time() * 1000)}.png"
    img.save(out, optimize=True)
    return out


def _now() -> str:
    from samclips.core.timefmt import now_label

    return now_label()  # "Sat 21 Nov · 1:05 PM"


# ---------------------------------------------------------------- /campaigns

ROW_H = 210
THUMB = (300, 169)  # 16:9


def campaigns_board(
    items: list[CampaignItem], title: str = "Top campaigns", subtitle: str = "Best fit for your niche"
) -> Path:
    """Ranked campaign rows (see module docstring)."""
    height = PAD + 116 + len(items) * (ROW_H + GAP) + PAD - GAP
    img, d, y = _header(title, f"{subtitle} · {_now()}", height)  # /discover: best fit · /campaigns: yours
    for it in items:
        # White card for the row
        d.rounded_rectangle((PAD, y, W - PAD, y + ROW_H), radius=26, fill=WHITE)
        # Campaign picture (rounded) + rank badge + creator photo overlapping its corner
        tx, ty = PAD + 20, y + (ROW_H - THUMB[1]) // 2
        pic, mask = _round(_picture(it.banner, THUMB), 18)
        img.paste(pic, (tx, ty), mask)
        d.ellipse((tx - 10, ty - 10, tx + 42, ty + 42), fill=ORANGE, outline=WHITE, width=4)
        d.text((tx + 16, ty + 16), str(it.rank), font=_font("bold", 26), fill=WHITE, anchor="mm")
        face = _face(it.avatar, it.avatar_name, 70, ring=5)
        img.paste(face, (tx + THUMB[0] - face.width + 14, ty + THUMB[1] - face.height + 14), face)
        # Text: who · where, the title (2 lines), chips
        x0, x1 = tx + THUMB[0] + 34, W - PAD - 24
        d.text(
            (x0, y + 20), _fit(it.subtitle, _font("regular", 24), x1 - x0 - 120), font=_font("regular", 24), fill=MUTED
        )
        # Fit score, top right
        sf = _font("bold", 24)
        label = f"Fit {it.score:.0f}"
        sw = int(sf.getlength(label)) + 28
        d.rounded_rectangle((x1 - sw, y + 16, x1, y + 52), radius=18, fill=ORANGE_BG)
        d.text((x1 - sw / 2, y + 34), label, font=sf, fill=ORANGE, anchor="mm")
        tf = _font("bold", 31)
        lines = _wrap(it.title, tf, x1 - x0, lines=2)
        for i, line in enumerate(lines):
            d.text((x0, y + 56 + i * 40), line, font=tf, fill=INK)
        cx, cy = x0, y + ROW_H - 62
        for text, tone in it.chips:
            cx = _chip(d, cx, cy, text, tone, size=23, max_x=x1)
        y += ROW_H + GAP
    return _save(img, "campaigns")


# ---------------------------------------------------------------- /creators

COLS = 3
CELL_H = 330


def creators_board(items: list[CreatorItem]) -> Path:
    """Grid of creator cards: photo, name, two stat lines, best-campaign chip."""
    rows = max(1, (len(items) + COLS - 1) // COLS)
    cell_w = (W - 2 * PAD - (COLS - 1) * GAP) // COLS
    height = PAD + 116 + rows * (CELL_H + GAP) + PAD - GAP
    img, d, y0 = _header("Creators", f"Who we clip and who has campaigns · {_now()}", height)
    for i, it in enumerate(items):
        r, c = divmod(i, COLS)
        x, y = PAD + c * (cell_w + GAP), y0 + r * (CELL_H + GAP)
        d.rounded_rectangle((x, y, x + cell_w, y + CELL_H), radius=26, fill=WHITE)
        face = _face(it.avatar, it.name, 120, ring=0)
        img.paste(face, (x + (cell_w - face.width) // 2, y + 22), face)
        mid = x + cell_w / 2
        d.text(
            (mid, y + 170), _fit(it.name, _font("bold", 30), cell_w - 30), font=_font("bold", 30), fill=INK, anchor="mm"
        )
        d.text(
            (mid, y + 208),
            _fit(it.line1, _font("regular", 22), cell_w - 30),
            font=_font("regular", 22),
            fill=MUTED,
            anchor="mm",
        )
        d.text(
            (mid, y + 238),
            _fit(it.line2, _font("regular", 22), cell_w - 30),
            font=_font("regular", 22),
            fill=MUTED,
            anchor="mm",
        )
        if it.chip:
            text, tone = it.chip
            f = _font("semibold", 22)
            text = _fit(text, f, cell_w - 60)
            w = int(f.getlength(text)) + 30
            _chip(d, int(mid - w / 2), y + CELL_H - 62, text, tone, size=22, max_x=x + cell_w)
    return _save(img, "creators")


# ---------------------------------------------------------------- /live

LIVE_H = 150
PLATFORM_NAMES = {"youtube": "YouTube", "twitch": "Twitch", "kick": "Kick"}  # how platform names are written
_STATUS = {
    "recording": ("● Recording", "red"),
    "live": ("● Live", "green"),
    "error": ("Problem", "orange"),
    "off": ("Off", "grey"),
    "idle": ("Offline", "grey"),
}


def live_board(items: list[LiveItem], watcher_running: bool) -> Path:
    """Watchlist rows: photo, name + platform, status pill, details of a running recording."""
    height = PAD + 116 + max(1, len(items)) * (LIVE_H + GAP) + PAD - GAP
    sub = "Live watcher running" if watcher_running else "Live watcher NOT running"
    img, d, y = _header("Live", f"{sub} · {_now()}", height)
    for it in items:
        d.rounded_rectangle((PAD, y, W - PAD, y + LIVE_H), radius=26, fill=WHITE)
        face = _face(it.avatar, it.name, 96, ring=0)
        img.paste(face, (PAD + 24, y + (LIVE_H - face.height) // 2), face)
        x0 = PAD + 24 + 96 + 28
        label, tone = _STATUS.get(it.status, _STATUS["idle"])
        pf = _font("semibold", 24)
        pw = int(pf.getlength(label)) + 32
        _chip(d, W - PAD - 24 - pw, y + 24, label, tone, size=24)
        d.text((x0, y + 26), _fit(it.name, _font("bold", 32), W - PAD - x0 - pw - 60), font=_font("bold", 32), fill=INK)
        d.text(
            (x0, y + 70),
            PLATFORM_NAMES.get(it.platform, it.platform.capitalize()),
            font=_font("regular", 24),
            fill=MUTED,
        )
        if it.detail:
            d.text(
                (x0, y + 104),
                _fit(it.detail, _font("regular", 22), W - PAD - x0 - 24),
                font=_font("regular", 22),
                fill=MUTED,
            )
        y += LIVE_H + GAP
    if not items:
        d.text((W / 2, y + LIVE_H / 2), "Watchlist is empty", font=_font("regular", 28), fill=MUTED, anchor="mm")
    return _save(img, "live")
