"""
notify/cards.py — picture cards for Telegram alerts, in the dashboard's look.

    campaign_card(campaign) → PNG path

    ┌─────────────────────────────────────────┐
    │          campaign banner (16:9)          │
    │  ◯ ← creator picture overlapping        │
    ├─────────────────────────────────────────┤
    │ Kai Cenat · Content Rewards              │
    │ Kai Cenat - $10,000 GTA 6 Pool Campaign │
    │ [$10K pool] [$9.2K left] [TikTok · YT]   │
    │ ███████░░░  budget used                  │
    └─────────────────────────────────────────┘

Pictures come from what Campaign Scout already saved (scout/pictures.py, avatars.py) — nothing is
downloaded twice. Missing banner → orange/purple gradient; missing creator picture → initials.
Fonts: Segoe UI (on every Windows), Pillow's default otherwise.
"""

import logging
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

log = logging.getLogger(__name__)

W = 1080  # card width (px); banner is 16:9 above the text panel
BANNER_H = W * 9 // 16
PANEL_H = 330
AVATAR = 168
PAD = 48

# Dashboard colours (light theme)
WHITE = (255, 255, 255)
INK = (30, 30, 30)
MUTED = (115, 115, 115)
CHIP = (242, 242, 242)
ORANGE, ORANGE_BG = (242, 107, 29), (255, 241, 232)
PURPLE, PURPLE_BG = (139, 92, 246), (243, 236, 255)
GREEN, GREEN_BG = (20, 153, 95), (231, 247, 239)

_FONTS = {"regular": "segoeui.ttf", "semibold": "seguisb.ttf", "bold": "segoeuib.ttf"}


def _font(weight: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(_FONTS[weight], size)
    except OSError:  # not Windows / font missing
        return ImageFont.load_default(size)


def _money(x: float) -> str:
    """$10K / $885 / $2.5"""
    if x >= 1000:
        return f"${x / 1000:.1f}K".replace(".0K", "K")
    return f"${x:,.0f}" if x >= 100 else f"${x:g}"


def _fit(text: str, font: Any, width: int) -> str:
    """Cut `text` with … so it fits in `width` px."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _banner(path: Path | None) -> Image.Image:
    """The campaign picture cropped to 16:9, or a soft gradient."""
    if path and path.exists():
        try:
            return ImageOps.fit(Image.open(path).convert("RGB"), (W, BANNER_H))
        except OSError:
            pass
    grad = Image.new("RGB", (W, BANNER_H))
    draw = ImageDraw.Draw(grad)
    for x in range(W):  # orange → purple
        t = x / W
        draw.line(
            [(x, 0), (x, BANNER_H)], fill=tuple(int(a + (b - a) * t) for a, b in zip(ORANGE_BG, PURPLE_BG, strict=True))
        )
    return grad


def _avatar(path: Path | None, name: str) -> Image.Image:
    """Round creator picture with a white ring; initials when there's no picture."""
    size = AVATAR
    if path and path.exists():
        try:
            pic = ImageOps.fit(Image.open(path).convert("RGB"), (size, size))
        except OSError:
            pic = None
    else:
        pic = None
    if pic is None:
        pic = Image.new("RGB", (size, size), ORANGE_BG)
        initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
        f = _font("bold", 64)
        d = ImageDraw.Draw(pic)
        d.text((size / 2, size / 2), initials, font=f, fill=ORANGE, anchor="mm")
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    ring = Image.new("RGBA", (size + 16, size + 16), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((0, 0, size + 15, size + 15), fill=WHITE)
    ring.paste(pic, (8, 8), mask)
    return ring


def _chip(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, fg: tuple, bg: tuple) -> int:
    """Rounded pill at (x, y); returns the x after it."""
    f = _font("semibold", 30)
    w = int(f.getlength(text)) + 40
    draw.rounded_rectangle((x, y, x + w, y + 54), radius=27, fill=bg)
    draw.text((x + 20, y + 27), text, font=f, fill=fg, anchor="lm")
    return x + w + 12


def campaign_card(c: Any, site_name: str, banner: Path | None, avatar: Path | None) -> Path:
    """Draw the card for campaign row `c`; returns a temp PNG path (the caller sends it)."""
    card = Image.new("RGB", (W, BANNER_H + PANEL_H), WHITE)
    card.paste(_banner(banner), (0, 0))
    draw = ImageDraw.Draw(card)

    # Score badge on the banner (top right), like the dashboard card
    f = _font("bold", 34)
    label = f"Fit {c.score:.0f}"  # (no ★: Segoe UI has no star glyph)
    bw = int(f.getlength(label)) + 44
    draw.rounded_rectangle((W - PAD - bw, 32, W - PAD, 96), radius=32, fill=WHITE)
    draw.text((W - PAD - bw / 2, 64), label, font=f, fill=ORANGE, anchor="mm")

    # Creator picture overlapping banner and panel
    name = c.creator or c.organizer or site_name
    card.paste(av := _avatar(avatar, name), (PAD - 8, BANNER_H - AVATAR // 2 - 8), av)

    # Text panel
    x0 = PAD + AVATAR + 24
    draw.text((x0, BANNER_H + 18), _fit(f"{name} · {site_name}", _font("regular", 32), W - x0 - PAD),
              font=_font("regular", 32), fill=MUTED)  # fmt: skip
    title_font = _font("bold", 44)
    draw.text((PAD, BANNER_H + AVATAR // 2 + 34), _fit(c.title, title_font, W - 2 * PAD), font=title_font, fill=INK)

    # Chips: pay, money left, platforms
    y = BANNER_H + AVATAR // 2 + 108
    x = PAD
    if c.pay_model == "pool" and c.pool_usd:
        x = _chip(draw, x, y, f"{_money(c.pool_usd)} pool", PURPLE, PURPLE_BG)
    elif c.rate_per_1k:
        x = _chip(draw, x, y, f"{_money(c.rate_per_1k)} / 1K views", GREEN, GREEN_BG)
    left = None
    if c.budget_usd:
        left = max(0.0, c.budget_usd - (c.spent_usd or 0))
        x = _chip(draw, x, y, f"{_money(left)} left", ORANGE, ORANGE_BG)
    platforms = " · ".join(p.replace("YouTube Shorts", "YouTube").replace("Instagram Reels", "Instagram")
                           for p in (c.platforms or [])[:4])  # fmt: skip
    if platforms and x < W - 200:
        _chip(draw, x, y, _fit(platforms, _font("semibold", 30), W - x - PAD - 40), INK, CHIP)

    # Budget bar (how much of the budget is already paid out)
    if c.budget_usd:
        by = BANNER_H + PANEL_H - 40
        used = min(1.0, (c.spent_usd or 0) / c.budget_usd)
        draw.rounded_rectangle((PAD, by, W - PAD, by + 12), radius=6, fill=CHIP)
        if used > 0:
            draw.rounded_rectangle((PAD, by, PAD + max(12, int((W - 2 * PAD) * used)), by + 12), radius=6, fill=ORANGE)

    else:  # no budget bar → trim the empty strip at the bottom
        card = card.crop((0, 0, W, BANNER_H + PANEL_H - 50))

    out = Path(tempfile.gettempdir()) / f"samclips_campaign_{c.id}.png"
    card.save(out, optimize=True)
    return out
