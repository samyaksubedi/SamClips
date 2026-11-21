"""
styles/schemas.py — the Style Template format.

A template is the recipe the renderer follows. Templates are LAYERED (see styles/store.py):
    default → niche (e.g. gta) → creator (e.g. ishowspeed)
Each layer only lists what it changes; everything else comes from the layer below.

v2 (Phase 2b): bundled fonts, caption pop animation, zoom punches on loud moments,
generated sound effects (boom on punches, rewind on the cold-open jump).
Beat-sync (2c) and auto-generated templates (2d) extend this same model.
"""

from typing import Literal

from pydantic import BaseModel, Field


class CaptionStyle(BaseModel):
    """How the burned-in captions look."""

    mode: Literal["word_by_word", "off"] = "word_by_word"
    # Bundled fonts: Anton, Bebas Neue, Luckiest Guy, Bangers, Archivo Black (or any installed font)
    font: str = "Anton"
    size: int = 96
    color: str = "#FFFFFF"  # normal word colour
    highlight: str = "#FFE600"  # colour of the word being spoken right now
    outline_color: str = "#000000"
    outline: int = 7
    shadow: int = 2
    position: Literal["upper", "center", "lower"] = "center"
    max_words: int = Field(default=3, ge=1, le=8)  # words shown at once
    uppercase: bool = True
    censor: bool = True  # swear words shown as F**K in captions (brand campaigns often require it)
    # pop = the active word grows from 80% to 110% (CapCut-style); none = static highlight
    animation: Literal["pop", "none"] = "pop"


class HookStyle(BaseModel):
    """The text box shown at the top during the first seconds."""

    show: bool = True
    seconds: float = 2.5
    font: str = "Archivo Black"
    size: int = 62
    text_color: str = "#000000"
    box_color: str = "#FFFFFF"


class EditingStyle(BaseModel):
    """Cutting rules."""

    cut_silence: bool = True
    max_gap_sec: float | None = None  # None → use SAMCLIPS_SILENCE_MAX_GAP


class PunchStyle(BaseModel):
    """Quick zoom-in on the loudest moments (yells, big reactions)."""

    # OFF by default: the user disliked the zoom punch + generated boom (2026-11-19)
    enabled: bool = False
    zoom: float = Field(default=1.12, ge=1.0, le=1.5)  # 1.12 = zoom 12% in, then ease back out
    # A word counts as "loud" when it's this many dB above the clip's typical speech level
    loud_db: float = 6.0
    min_gap_sec: float = 3.0  # never two punches closer than this
    max_per_minute: int = 10
    sfx: str | None = "boom"  # sound on each punch (None = silent punch)
    sfx_volume: float = 0.55


class ColdOpenStyle(BaseModel):
    """Show the payoff first, then rewind and play the clip from the start."""

    # ON (user 2026-11-22: keep the payoff-first opening, but the join must be smooth — see
    # render/service.py: both inputs are normalised to the same frame grid before joining)
    enabled: bool = True
    # Only on clips long enough to benefit: on a 7–15 s clip the teaser is just the same thing twice
    # (user feedback 2026-11-20). The clip (without teaser) must be ≥ min_clip_sec, and the teaser
    # may be at most max_share of it — otherwise the clip plays normally without a cold open.
    min_clip_sec: float = 25.0
    max_share: float = 0.2
    flash: bool = False  # white flash at the "rewind" point (off: user didn't like it, 2026-11-19)
    sfx: str | None = None  # sound at the jump back, e.g. "rewind" (off by default)
    sfx_volume: float = 0.7


class AudioStyle(BaseModel):
    """Audio processing."""

    loudness_lufs: float = -14.0  # social-media standard loudness


class StyleTemplate(BaseModel):
    """Full recipe for one look."""

    name: str = "default"
    # Clip length range for this niche/creator (None = SAMCLIPS_CLIP_MIN_SEC / MAX_SEC settings);
    # the Viral Indexer fills these from what performs best
    clip_min_sec: float | None = None
    clip_max_sec: float | None = None
    # auto = analyse every shot (faces, two people, facecam, nobody) and pick the best layout;
    # the others force one layout for the whole clip
    layout: Literal["auto", "center_crop", "fit", "fit_blur", "facecam_split"] = "auto"
    captions: CaptionStyle = CaptionStyle()
    hook: HookStyle = HookStyle()
    editing: EditingStyle = EditingStyle()
    punch: PunchStyle = PunchStyle()
    cold_open: ColdOpenStyle = ColdOpenStyle()
    audio: AudioStyle = AudioStyle()
