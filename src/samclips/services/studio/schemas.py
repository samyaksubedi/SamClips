"""
studio/schemas.py — the Studio project format (saved as <data>/studio/<id>/project.json).

Every setting the editor shows lives here, grouped like the editor's panels:
    source / trim / speed          which video and which part of it
    framing                        aspect ratio, layout (solo / split / trio / centered), crop boxes
    backdrop / frame               what fills the space behind the video, rounded corners, padding
    headline / captions            the hook text and the spoken-word captions
    card                           whole-video template (post card, podcast bar, news bar, ...)
    watermark / music / outro      branding, background music, end card
    export                         resolution, encoder, where to save

All positions are stored as fractions (0–1) or percents, never pixels, so the same project
renders at 720p or 4K and in any aspect ratio.
"""

from typing import Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- source + framing


class SourceVideo(BaseModel):
    """The video being edited (facts are read once with ffprobe when it is opened)."""

    path: str = ""
    name: str = ""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    fps: float = 30.0
    has_audio: bool = True
    # The SamClips source this came from (its Whisper transcript is reused for captions)
    source_id: int | None = None


class CropBox(BaseModel):
    """
    One crop window on the source video, as fractions of the source size.
    Only x, y and the WIDTH are free: the height always follows from the tile it fills
    (the box keeps the tile's shape, so nothing is ever stretched).
    """

    x: float = Field(default=0.25, ge=0, le=1)  # left edge
    y: float = Field(default=0.0, ge=0, le=1)  # top edge
    w: float = Field(default=0.5, gt=0, le=1)  # width


class Framing(BaseModel):
    """Aspect ratio + layout + crop boxes."""

    aspect: Literal["9:16", "1:1", "4:5", "16:9", "4:3"] = "9:16"
    # solo = one crop fills the frame, split = two stacked, trio = three stacked,
    # centered = the whole picture shown on a backdrop
    layout: Literal["solo", "split", "trio", "centered"] = "solo"
    # Up to three crop boxes (solo uses the first, split two, trio three)
    crops: list[CropBox] = Field(default_factory=lambda: [CropBox(), CropBox(x=0.0), CropBox(x=0.5)])
    # Split: share of the height the TOP box gets (the rest goes to the bottom box)
    split_ratio: float = Field(default=0.5, ge=0.2, le=0.8)
    # Centered: video width as a share of the canvas width, and its centre position (fractions)
    scale: float = Field(default=1.0, ge=0.3, le=1.6)
    pos_x: float = Field(default=0.5, ge=0, le=1)
    pos_y: float = Field(default=0.5, ge=0, le=1)


class Gradient(BaseModel):
    """Two-colour gradient."""

    start: str = "#111827"
    end: str = "#4F46E5"
    flow: Literal["vertical", "horizontal", "diagonal", "radial"] = "vertical"


class Backdrop(BaseModel):
    """What fills the empty space behind a Centered / padded video."""

    kind: Literal["blur", "color", "gradient", "image", "black"] = "blur"
    blur: int = Field(default=20, ge=0, le=60)  # blur radius (subtle 10 · medium 20 · heavy 35)
    dim: float = Field(default=0.15, ge=0, le=0.9)  # darken the blurred copy a little
    color: str = "#121218"
    gradient: Gradient = Gradient()
    image: str = ""  # file name inside the project's media folder
    image_blur: int = Field(default=0, ge=0, le=60)
    image_dim: float = Field(default=0.0, ge=0, le=0.9)


class Frame(BaseModel):
    """Rounded corners + padding of the video area."""

    radius: int = Field(default=0, ge=0, le=120)  # px at 1080 wide (scaled with resolution)
    padding: int = Field(default=0, ge=0, le=160)  # px at 1080 wide, from the canvas edges


# --------------------------------------------------------------------------- text


Casing = Literal["as_is", "upper", "lower", "title", "camel", "sentence"]


class Stroke(BaseModel):
    """Outline around letters."""

    on: bool = True
    color: str = "#000000"
    width: float = Field(default=6, ge=0, le=20)


class Shadow(BaseModel):
    """Drop shadow under letters."""

    on: bool = False
    color: str = "#000000"
    x: float = 3
    y: float = 4
    blur: float = Field(default=2, ge=0, le=20)
    opacity: float = Field(default=0.6, ge=0, le=1)


class Glow(BaseModel):
    """Soft coloured glow around letters (a blurred copy underneath)."""

    on: bool = False
    color: str = "#FFE600"
    intensity: float = Field(default=8, ge=1, le=30)
    opacity: float = Field(default=0.7, ge=0, le=1)


class Banner(BaseModel):
    """Box behind text."""

    style: Literal["none", "full", "fitted", "per_line"] = "none"
    color: str = "#000000"
    opacity: float = Field(default=0.75, ge=0, le=1)
    radius: int = Field(default=18, ge=0, le=80)  # headline only (captions use square boxes)
    pad_x: int = Field(default=28, ge=0, le=120)
    pad_y: int = Field(default=16, ge=0, le=120)


class Headline(BaseModel):
    """
    The hook text (a still overlay). Inline tags style single words:
        [c=#FF3B30]red[/c]   [b]bold[/b]   [s=130]bigger[/s]   [f=Anton]other font[/f]
    """

    text: str = ""
    font: str = "Inter"
    size: int = Field(default=64, ge=12, le=200)
    color: str = "#FFFFFF"
    bold: bool = True
    casing: Casing = "as_is"
    align: Literal["left", "center", "right"] = "center"
    y_pct: float = Field(default=14, ge=0, le=100)  # centre of the text block, % of canvas height
    width_pct: float = Field(default=86, ge=30, le=100)  # wrap width, % of canvas width
    line_spacing: float = Field(default=1.15, ge=0.8, le=2.0)
    stroke: Stroke = Stroke(on=False, width=4)
    shadow: Shadow = Shadow()
    banner: Banner = Banner(style="fitted", color="#000000", opacity=0.8)
    start: float = 0.0  # seconds into the clip
    end: float | None = None  # None = until the end


class Captions(BaseModel):
    """Spoken-word captions."""

    source: Literal["auto", "srt", "none"] = "auto"  # auto = Whisper on the trimmed part
    srt: str = ""  # imported .srt file name (media folder)
    language: str | None = None  # force Whisper's language (None = detect)
    font: str = "Anton"
    size: int = Field(default=84, ge=12, le=200)
    color: str = "#FFFFFF"
    highlight: str = "#FFE600"
    casing: Casing = "upper"
    spacing: float = Field(default=0, ge=-5, le=20)
    max_words: int = Field(default=3, ge=1, le=10)
    animation: Literal["pop_in", "pop_in_full", "one_by_one", "build_up", "highlight", "static"] = "pop_in"
    y_pct: float = Field(default=72, ge=0, le=100)
    stroke: Stroke = Stroke()
    shadow: Shadow = Shadow()
    glow: Glow = Glow()
    banner: Banner = Banner()
    censor: bool = False


# --------------------------------------------------------------------------- templates + branding


CardKind = Literal["none", "post", "comment", "podcast", "news", "quote", "terminal", "insight", "notification"]


class Card(BaseModel):
    """
    Whole-video template: a designed card around / over the video.
    The same fields are used by every card; each card shows the ones it needs.
    """

    kind: CardKind = "none"
    theme: Literal["light", "dark"] = "dark"
    name: str = "Your Name"
    handle: str = "@yourhandle"
    avatar: str = ""  # media file name (empty = a coloured circle with the initial)
    verified: bool = True
    text: str = "Wait for it…"  # post text / quote / news headline / command
    secondary: str = ""  # episode / subtitle / author / time
    accent: str = "#FF3B30"


Platform = Literal[
    "none", "youtube", "tiktok", "instagram", "x", "twitch", "kick", "facebook", "discord",
    "snapchat", "threads", "telegram", "whatsapp", "reddit", "linkedin", "spotify", "github",
]  # fmt: skip


class Watermark(BaseModel):
    """Handle / logo watermark (+ an optional second one, e.g. a hashtag)."""

    on: bool = False
    platform: Platform = "tiktok"
    handle: str = "@yourhandle"
    image: str = ""  # own logo (media file); replaces the badge when set
    size: int = Field(default=34, ge=12, le=120)
    opacity: float = Field(default=0.85, ge=0.05, le=1)
    x_pct: float = Field(default=8, ge=0, le=100)  # top-left corner of the watermark
    y_pct: float = Field(default=7, ge=0, le=100)
    second_on: bool = False
    second_text: str = "#fyp"
    second_x_pct: float = Field(default=70, ge=0, le=100)
    second_y_pct: float = Field(default=93, ge=0, le=100)


class Music(BaseModel):
    """Background music."""

    file: str = ""  # media file name ("" = no music)
    volume: float = Field(default=0.18, ge=0, le=1.5)
    offset: float = Field(default=0.0, ge=0)  # start the song this many seconds in
    duck: bool = True  # lower the music while people talk
    # Volume rise into the outro (OFF by default: the user dislikes added effects)
    rise_into_outro: bool = False
    peak_volume: float = Field(default=0.6, ge=0, le=1.5)
    rise_sec: float = Field(default=4.0, ge=0.5, le=15)


class Outro(BaseModel):
    """End card."""

    on: bool = False
    kind: Literal["template", "file"] = "template"
    file: str = ""  # own video/image (media file)
    duration: float = Field(default=2.5, ge=0.5, le=10)
    text: str = "Follow for more"
    bg: str = "#FFFFFF"
    text_color: str = "#111111"
    logo: str = ""  # picture shown above the text (media file; empty = the handle's initial)
    logo_radius: float = Field(default=0.5, ge=0, le=0.5)  # 0.5 = round, 0 = square
    anim_sec: float = Field(default=0.6, ge=0.1, le=2)


class ExportSettings(BaseModel):
    """How and where the finished video is written."""

    resolution: Literal["720", "1080", "1440", "2160", "source"] = "1080"
    encoder: Literal["auto", "nvenc", "cpu"] = "auto"
    folder: str = ""  # "" = the project's exports folder
    name: str = ""  # "" = project name


# --------------------------------------------------------------------------- the project


class Trim(BaseModel):
    """The part of the source that is used (seconds)."""

    start: float = 0.0
    end: float = 0.0  # 0 = until the end of the video


class Style(BaseModel):
    """Everything that is a LOOK (what presets and "import settings" copy) — not the video itself."""

    framing: Framing = Framing()
    backdrop: Backdrop = Backdrop()
    frame: Frame = Frame()
    headline: Headline = Headline()
    captions: Captions = Captions()
    card: Card = Card()
    watermark: Watermark = Watermark()
    music: Music = Music()
    outro: Outro = Outro()
    export: ExportSettings = ExportSettings()


class Project(Style):
    """A Studio project = a source video, the part of it to use, and the look."""

    id: str = ""
    name: str = "Untitled Project"
    created_at: str = ""
    updated_at: str = ""
    source: SourceVideo = SourceVideo()
    trim: Trim = Trim()
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
