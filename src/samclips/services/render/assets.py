"""
render/assets.py — fonts and sound effects the renderer uses.

Fonts: free Google Fonts (OFL / Apache licence → free for commercial use), downloaded once
into C:\\SamClipsData\\assets\\fonts and loaded by the subtitle renderer straight from that folder
(no need to install them in Windows).

Sound effects: GENERATED with ffmpeg's audio generators (sine waves, noise, envelopes),
so there is zero copyright risk — no downloaded SFX packs.
    boom    deep bass drop for zoom punches (like the classic "vine boom")
    whoosh  airy swoosh for transitions
    rewind  falling "tape stop" sweep for the cold-open jump back
"""

import logging
from pathlib import Path

import httpx

from samclips import paths
from samclips.core.ffmpeg import run_ffmpeg

log = logging.getLogger(__name__)

# Font family name (as used in templates/ASS) → download path in the google/fonts repository
FONTS = {
    "Anton": "ofl/anton/Anton-Regular.ttf",
    "Bebas Neue": "ofl/bebasneue/BebasNeue-Regular.ttf",
    "Luckiest Guy": "apache/luckiestguy/LuckiestGuy-Regular.ttf",
    "Bangers": "ofl/bangers/Bangers-Regular.ttf",
    "Archivo Black": "ofl/archivoblack/ArchivoBlack-Regular.ttf",
    # Studio fonts (PLAN "Studio"): clean UI-style text for cards, headlines and outros
    "Inter": "ofl/inter/Inter[opsz,wght].ttf",
    "Poppins": "ofl/poppins/Poppins-Bold.ttf",
    "Montserrat": "ofl/montserrat/Montserrat[wght].ttf",
    "Instrument Serif": "ofl/instrumentserif/InstrumentSerif-Regular.ttf",
    "JetBrains Mono": "ofl/jetbrainsmono/JetBrainsMono[wght].ttf",
}
_FONT_BASE = "https://raw.githubusercontent.com/google/fonts/main/"

# Sound effect name → ffmpeg audio-generator recipe (48 kHz stereo)
SFX_RECIPES = {
    # Sine wave whose pitch drops from ~110 Hz to 50 Hz while the volume fades out = bass boom
    "boom": "aevalsrc='0.95*sin(2*PI*(50+60*exp(-9*t))*t)*exp(-3.5*t)|0.95*sin(2*PI*(50+60*exp(-9*t))*t)*exp(-3.5*t)':"
    "s=48000:d=1.0",
    # Pink noise through a band-pass filter, faded in and out = whoosh
    "whoosh": "anoisesrc=d=0.5:c=pink:a=0.7:r=48000,bandpass=f=1400:width_type=o:w=2,"
    "afade=t=in:d=0.25,afade=t=out:st=0.25:d=0.25,pan=stereo|c0=c0|c1=c0",
    # Pitch falling from 900 Hz towards 120 Hz over 0.6 s = "tape stop / rewind"
    "rewind": "aevalsrc='0.45*sin(2*PI*(900*t-650*t*t))*(1-t/0.65)|0.45*sin(2*PI*(900*t-650*t*t))*(1-t/0.65)':"
    "s=48000:d=0.6",
}


def fonts_dir() -> Path:
    """Folder with the downloaded fonts."""
    return paths.data_dir() / "assets" / "fonts"


def sfx_dir() -> Path:
    """Folder with the generated sound effects."""
    return paths.data_dir() / "assets" / "sfx"


def ensure_fonts() -> Path:
    """Download any missing fonts (once) and return the fonts folder."""
    folder = fonts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for name, rel in FONTS.items():
        target = folder / Path(rel).name
        if target.exists() and target.stat().st_size > 10_000:
            continue
        try:
            resp = httpx.get(_FONT_BASE + rel, follow_redirects=True, timeout=30)
            resp.raise_for_status()
            target.write_bytes(resp.content)
            log.info("Downloaded font %s", name)
        except Exception as exc:  # pragma: no cover - network dependent
            # Missing font is not fatal: libass falls back to a system font
            log.warning("Could not download font %s: %s", name, exc)
    return folder


def font_file(family: str) -> Path | None:
    """The downloaded .ttf of a font family (None = unknown family / not downloaded yet)."""
    rel = FONTS.get(family)
    if rel is None:
        return None
    path = fonts_dir() / Path(rel).name
    return path if path.exists() else None


def ensure_sfx() -> dict[str, Path]:
    """Generate any missing sound effects (once) and return {name: wav_path}."""
    folder = sfx_dir()
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, recipe in SFX_RECIPES.items():
        target = folder / f"{name}.wav"
        if not target.exists():
            # -f lavfi lets ffmpeg use a generator expression as its "input file"
            run_ffmpeg(["-f", "lavfi", "-i", recipe, "-c:a", "pcm_s16le", str(target)])
            log.info("Generated sound effect %s", name)
        result[name] = target
    return result
