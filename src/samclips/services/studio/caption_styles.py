"""
studio/caption_styles.py — 66 ready-made caption styles (22 looks × 3 colours), our own designs.

Each look sets the font, size, casing, animation and effects; the colour version sets the accent
(highlight / glow / box colour). Applying a style keeps the caption SOURCE (Whisper / .srt),
the language, picked-word styles and auto emoji — only the look changes.
"""

# Data tables below keep one entry per line, even when long
# ruff: noqa: E501

from samclips.services.studio.schemas import Captions, Project

# The three colour versions of every look: (name, accent colour)
PALETTES = [("Yellow", "#FFE600"), ("Green", "#2BFF88"), ("Red", "#FF3B30")]

# Look name → caption settings ("{accent}" is replaced by the palette colour)
LOOKS: dict[str, dict] = {
    "Hormozi": {"font": "Anton", "size": 92, "casing": "upper", "animation": "pop_in", "max_words": 3,
                "highlight": "{accent}", "stroke": {"on": True, "width": 7, "color": "#000000"}},
    "Beast": {"font": "Luckiest Guy", "size": 98, "casing": "upper", "animation": "bounce", "max_words": 2,
              "highlight": "{accent}", "stroke": {"on": True, "width": 9, "color": "#000000"},
              "shadow": {"on": True, "x": 0, "y": 7, "blur": 0, "opacity": 0.9, "color": "#000000"}},
    "Bounce": {"font": "Poppins", "size": 84, "casing": "title", "animation": "bounce", "max_words": 3,
               "highlight": "{accent}", "stroke": {"on": True, "width": 6, "color": "#000000"}},
    "Karaoke": {"font": "Montserrat", "size": 76, "casing": "upper", "animation": "karaoke", "max_words": 4,
                "highlight": "{accent}", "stroke": {"on": True, "width": 5, "color": "#000000"}},
    "Box Pop": {"font": "Anton", "size": 88, "casing": "upper", "animation": "box_pop", "max_words": 3,
                "highlight": "{accent}", "color": "#FFFFFF", "stroke": {"on": True, "width": 5, "color": "#000000"}},
    "Typewriter": {"font": "JetBrains Mono", "size": 60, "casing": "as_is", "animation": "letters", "max_words": 5,
                   "highlight": "{accent}", "stroke": {"on": False}, "banner": {"style": "fitted", "color": "#000000", "opacity": 0.8}},
    "Neon": {"font": "Bebas Neue", "size": 104, "casing": "upper", "animation": "highlight", "max_words": 3,
             "highlight": "{accent}", "stroke": {"on": True, "width": 3, "color": "#000000"},
             "glow": {"on": True, "color": "{accent}", "intensity": 12, "opacity": 0.8}},
    "Minimal": {"font": "Inter", "size": 62, "casing": "as_is", "animation": "highlight", "max_words": 6,
                "highlight": "{accent}", "stroke": {"on": False},
                "shadow": {"on": True, "x": 0, "y": 3, "blur": 6, "opacity": 0.7, "color": "#000000"}},
    "Classic": {"font": "Inter", "size": 56, "casing": "as_is", "animation": "static", "max_words": 7, "y_pct": 84,
                "highlight": "{accent}", "stroke": {"on": False},
                "banner": {"style": "per_line", "color": "#000000", "opacity": 0.6}},
    "Podcast": {"font": "Poppins", "size": 72, "casing": "as_is", "animation": "highlight", "max_words": 4,
                "highlight": "{accent}", "stroke": {"on": True, "width": 5, "color": "#000000"}},
    "Gaming": {"font": "Bangers", "size": 96, "casing": "upper", "animation": "pop_in", "max_words": 3,
               "highlight": "{accent}", "stroke": {"on": True, "width": 8, "color": "#000000"},
               "glow": {"on": True, "color": "{accent}", "intensity": 8, "opacity": 0.6}},
    "Comic": {"font": "Bangers", "size": 92, "casing": "upper", "animation": "bounce", "max_words": 3,
              "color": "{accent}", "highlight": "#FFFFFF", "stroke": {"on": True, "width": 8, "color": "#000000"}},
    "Story": {"font": "Montserrat", "size": 64, "casing": "as_is", "animation": "slide_up", "max_words": 5,
              "color": "#111111", "highlight": "{accent}", "stroke": {"on": False},
              "banner": {"style": "fitted", "color": "#FFFFFF", "opacity": 0.95}},
    "News": {"font": "Archivo Black", "size": 60, "casing": "upper", "animation": "slide_up", "max_words": 5, "y_pct": 82,
             "color": "#FFFFFF", "highlight": "{accent}", "stroke": {"on": False},
             "banner": {"style": "full", "color": "#B00020", "opacity": 0.92}},
    "Elegant": {"font": "Instrument Serif", "size": 80, "casing": "as_is", "animation": "fade_in", "max_words": 5,
                "highlight": "{accent}", "stroke": {"on": False},
                "shadow": {"on": True, "x": 0, "y": 4, "blur": 8, "opacity": 0.6, "color": "#000000"}},
    "One Word": {"font": "Anton", "size": 116, "casing": "upper", "animation": "one_by_one", "max_words": 1, "y_pct": 55,
                 "highlight": "{accent}", "color": "#FFFFFF", "stroke": {"on": True, "width": 8, "color": "#000000"},
                 "glow": {"on": True, "color": "{accent}", "intensity": 6, "opacity": 0.5}},
    "Build Up": {"font": "Poppins", "size": 76, "casing": "upper", "animation": "build_up", "max_words": 4,
                 "highlight": "{accent}", "stroke": {"on": True, "width": 6, "color": "#000000"}},
    "Fade Words": {"font": "Inter", "size": 70, "casing": "as_is", "animation": "fade_in", "max_words": 5,
                   "highlight": "{accent}", "stroke": {"on": True, "width": 4, "color": "#000000"}},
    "Bold Italic": {"font": "Montserrat", "size": 80, "casing": "upper", "animation": "pop_in_full", "max_words": 3,
                    "italic": True, "highlight": "{accent}", "stroke": {"on": True, "width": 6, "color": "#000000"}},
    "Outline": {"font": "Anton", "size": 96, "casing": "upper", "animation": "highlight", "max_words": 3,
                "color": "#FFFFFF", "highlight": "#FFFFFF", "stroke": {"on": True, "width": 10, "color": "{accent}"}},
    "Motion FX": {"font": "Bebas Neue", "size": 100, "casing": "upper", "animation": "slide_up", "max_words": 3,
                  "highlight": "{accent}", "stroke": {"on": True, "width": 4, "color": "#000000"},
                  "glow": {"on": True, "color": "{accent}", "intensity": 10, "opacity": 0.7}},
    "Lower Third": {"font": "Inter", "size": 58, "casing": "as_is", "animation": "highlight", "max_words": 6, "y_pct": 86,
                    "highlight": "{accent}", "stroke": {"on": False},
                    "banner": {"style": "fitted", "color": "#0B0B10", "opacity": 0.85}},
}  # fmt: skip


def _fill(value, accent: str):  # noqa: ANN001, ANN202 - nested dict / str / number
    """Replace "{accent}" anywhere in a look's settings with the palette colour."""
    if isinstance(value, dict):
        return {k: _fill(v, accent) for k, v in value.items()}
    if isinstance(value, str):
        return value.replace("{accent}", accent)
    return value


def all_styles() -> dict[str, dict]:
    """key → {name, look, palette, accent, settings} for all 66 styles."""
    out = {}
    for look, settings in LOOKS.items():
        for pname, accent in PALETTES:
            key = f"{look.lower().replace(' ', '_')}_{pname.lower()}"
            out[key] = {"name": f"{look} {pname}", "look": look, "palette": pname, "accent": accent,
                        "settings": _fill(settings, accent)}  # fmt: skip
    return out


def list_styles() -> list[dict]:
    """The style gallery for the editor (with what the preview tile needs)."""
    out = []
    for key, st in all_styles().items():
        cfg = st["settings"]
        out.append(
            {
                "key": key, "name": st["name"], "look": st["look"], "accent": st["accent"],
                "font": cfg["font"], "animation": cfg["animation"], "casing": cfg["casing"],
                "color": cfg.get("color", "#FFFFFF"), "highlight": cfg.get("highlight", st["accent"]),
                "stroke": cfg.get("stroke", {}).get("on", True), "banner": cfg.get("banner", {}).get("style", "none"),
                "banner_color": cfg.get("banner", {}).get("color", "#000000"),
            }
        )  # fmt: skip
    return out


def apply_style(captions: Captions, key: str) -> Captions:
    """A copy of `captions` with style `key`'s look (source, language, picked words, emoji kept)."""
    st = all_styles()[key]
    base = Captions()  # unset effects go back to their defaults (a look without glow → glow off)
    data = base.model_dump()
    for field, value in st["settings"].items():
        if isinstance(value, dict):
            data[field] = {**data[field], **value}
        else:
            data[field] = value
    keep = {
        k: getattr(captions, k)
        for k in ("source", "srt", "language", "word_styles", "auto_emoji", "emoji_size", "censor")
    }
    if "y_pct" not in st["settings"]:
        keep["y_pct"] = captions.y_pct  # looks without their own position keep the user's
    data.update(keep)
    data["style_name"] = st["name"]
    return Captions.model_validate(data)


def apply_to_project(project: Project, key: str) -> Project:
    """Apply a caption style to a project."""
    project.captions = apply_style(project.captions, key)
    return project
