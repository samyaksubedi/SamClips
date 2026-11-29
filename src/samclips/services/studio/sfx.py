"""
studio/sfx.py — built-in sound effects for the Studio sound-effects track.

Made with ffmpeg's own audio generators (sine waves, noise, envelopes): no downloaded sound packs,
zero copyright risk. They are only ever used where the user puts them on the track.
    whoosh  airy swoosh          pop     short bubbly pop       bell    soft bell
    hit     punchy low hit       ding    bright notification   click   tiny click
    swoosh  fast rising swish    riser   2 s rising tone (into a reveal)
"""

# Data tables below keep one entry per line, even when long
# ruff: noqa: E501

from pathlib import Path

from samclips import paths
from samclips.core.ffmpeg import run_ffmpeg

# name → ffmpeg lavfi recipe (48 kHz)
RECIPES = {
    "whoosh": "anoisesrc=d=0.5:c=pink:a=0.7:r=48000,bandpass=f=1400:width_type=o:w=2,"
    "afade=t=in:d=0.25,afade=t=out:st=0.25:d=0.25",
    "pop": "aevalsrc='0.8*sin(2*PI*(380+900*exp(-40*t))*t)*exp(-28*t)':s=48000:d=0.18",
    "bell": "aevalsrc='0.5*(sin(2*PI*880*t)+0.5*sin(2*PI*1760*t)+0.25*sin(2*PI*2640*t))*exp(-4*t)':s=48000:d=1.2",
    "hit": "aevalsrc='0.9*sin(2*PI*(55+80*exp(-18*t))*t)*exp(-7*t)':s=48000:d=0.6",
    "ding": "aevalsrc='0.5*(sin(2*PI*1318*t)+0.4*sin(2*PI*2636*t))*exp(-6*t)':s=48000:d=0.8",
    "click": "aevalsrc='0.7*sin(2*PI*2200*t)*exp(-120*t)':s=48000:d=0.05",
    "swoosh": "anoisesrc=d=0.35:c=white:a=0.5:r=48000,highpass=f=2500,afade=t=in:d=0.2:curve=exp,afade=t=out:st=0.2:d=0.15",
    "riser": "aevalsrc='0.35*sin(2*PI*(200*t+300*t*t))*(t/2)':s=48000:d=2",
}
NAMES = list(RECIPES)


def sfx_dir() -> Path:
    """Where the generated sounds are kept."""
    return paths.data_dir() / "assets" / "studio_sfx"


def builtin(name: str) -> Path:
    """The built-in sound as a .wav, generated the first time it is used."""
    if name not in RECIPES:
        raise KeyError(name)
    folder = sfx_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.wav"
    if not target.is_file():
        run_ffmpeg(["-f", "lavfi", "-i", RECIPES[name], "-ac", "2", "-c:a", "pcm_s16le", str(target)])
    return target


def resolve(sound: str, media_dir: Path) -> Path | None:
    """A track item's sound file: a built-in name or a file in the project's media (None = missing)."""
    if sound in RECIPES:
        return builtin(sound)
    path = media_dir / sound
    return path if sound and path.is_file() else None
