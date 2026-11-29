"""
studio/bridge.py — Studio looks for the AUTOMATIC clipper (PLAN Studio item 17).

Settings (Settings page → Captions, or Telegram /settings):
    auto_caption_style   one of the 66 caption styles ("classic" = the clipper's own captions)
    auto_studio_preset   a saved Studio preset: its captions, headline look (for the hook),
                         watermark and auto emoji are used on every automatic clip
    auto_look_rotation   several looks (presets / caption styles, comma-separated) taken in turn,
                         so no two clips in a row look the same (PLAN scaling E); with a Creator
                         Playbook the looks that do well for that creator are picked more often

`clip_layers()` turns the clip's words + hook into the files the renderer adds on top of its own
picture: a Studio captions .ass, a hook picture, a watermark picture and emoji pictures.
The clipper keeps doing its own framing (faces, facecam, cold open) — only the look is borrowed.
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from samclips.config import get_settings
from samclips.services.studio import caption_styles, captions, emoji, overlays, store
from samclips.services.studio.geometry import plan as make_plan
from samclips.services.studio.schemas import Project, SourceVideo, Style
from samclips.services.transcribe.schemas import Word

log = logging.getLogger(__name__)


@dataclass
class ClipLayers:
    """What the renderer adds for a Studio look (paths are inside the clip's folder)."""

    captions_ass: str | None = None  # file name of the Studio captions (None = keep the clipper's)
    hook_png: str | None = None  # hook drawn with the preset's headline look
    hook_until: float = 0.0
    watermark_png: str | None = None
    emoji: list[tuple[float, float, str, int, int]] = field(default_factory=list)  # (start, end, file, x, y)
    look: str = ""  # which look this clip got ("preset:Bold" / "style:mrbeast") — learned per creator


@dataclass(frozen=True)
class Look:
    """One automatic-clip look: a saved Studio preset and/or one of the 66 caption styles."""

    preset: str = ""
    style: str = "classic"

    @property
    def name(self) -> str:
        """Stable label stored on the clip (Creator Playbook compares looks by it)."""
        return f"preset:{self.preset}" if self.preset else f"style:{self.style}"


def rotation() -> list[Look]:
    """
    The looks to rotate through (Settings → Captions → "Look rotation", comma-separated): each entry is
    a saved Studio preset name, or a caption style key. Empty = the single preset / style settings.
    (PLAN scaling E: automatic clips must look clearly edited — and not all the same.)
    """
    entries = [e.strip() for e in (get_settings().auto_look_rotation or "").split(",") if e.strip()]
    styles = caption_styles.all_styles()
    out = []
    for e in entries:
        if (store.presets_dir() / f"{store.safe_name(e)}.json").is_file():
            out.append(Look(preset=e))
        elif e in styles:
            out.append(Look(style=e))
        else:
            log.warning("Look rotation: %r is neither a saved preset nor a caption style — skipped", e)
    return out


def _single() -> Look | None:
    """The one look from the older settings (auto_studio_preset + auto_caption_style), None = off."""
    s = get_settings()
    style_key = s.auto_caption_style or "classic"
    preset = (s.auto_studio_preset or "").strip()
    if style_key == "classic" and not preset:
        return None
    return Look(preset=preset, style=style_key)


def active() -> bool:
    """Is a Studio look switched on for automatic clips?"""
    return bool(rotation()) or _single() is not None


def _state_file() -> Path:
    """Remembers the last look used, so the next clip gets a different one."""
    from samclips import paths

    return paths.data_dir() / "look_rotation.json"


def pick_look(weights: dict[str, float] | None = None) -> Look | None:
    """
    The look for the next clip: the next one in the rotation (never the same as the last clip's),
    or — with `weights` from the Creator Playbook (look name → how well it did) — a weighted pick
    among the looks other than the last one, so winners show up more but every look still gets tried.
    """
    import random

    looks = rotation()
    if not looks:
        return _single()
    if len(looks) == 1:
        return looks[0]
    state = _state_file()
    try:
        last = json.loads(state.read_text(encoding="utf-8")).get("last", "")
    except (OSError, ValueError):
        last = ""
    choices = [lk for lk in looks if lk.name != last] or looks
    if weights:
        # Unknown looks get the average weight (new looks are tried, not starved)
        avg = sum(weights.values()) / len(weights) if weights else 1.0
        w = [max(0.05, weights.get(lk.name, avg)) for lk in choices]
        chosen = random.choices(choices, weights=w, k=1)[0]
    else:
        names = [lk.name for lk in looks]
        nxt = (names.index(last) + 1) % len(looks) if last in names else 0
        chosen = looks[nxt] if looks[nxt].name != last else choices[0]
    try:
        state.write_text(json.dumps({"last": chosen.name}), encoding="utf-8")
    except OSError:
        log.debug("Couldn't save the look rotation state", exc_info=True)
    return chosen


def _look(chosen: Look | None = None) -> tuple[Project, Path | None] | None:
    """
    A 1080×1920 project carrying the look's preset + caption style, and the folder holding the
    preset's pictures (None = nothing chosen).
    """
    chosen = chosen or _single()
    if chosen is None:
        return None
    style_key, preset = chosen.style or "classic", chosen.preset.strip()
    if style_key == "classic" and not preset:
        return None
    project = Project(id="000000000000", source=SourceVideo(width=1920, height=1080, duration=600))
    preset_dir: Path | None = None
    if preset:
        f = store.presets_dir() / f"{store.safe_name(preset)}.json"
        if f.is_file():
            data = json.loads(f.read_text(encoding="utf-8"))
            style = Style.model_validate(data["style"])
            for k in Style.model_fields:
                setattr(project, k, getattr(style, k))
            origin = data.get("from_project")
            preset_dir = store.project_dir(origin) / "media" if origin else None
        else:
            log.warning("Studio preset %r not found — using the caption style only", preset)
    # The automatic clips are always vertical 1080p; cards / backdrops don't apply here
    project.framing.aspect, project.export.resolution, project.card.kind = "9:16", "1080", "none"
    project.captions.source = "auto"
    if style_key != "classic" and style_key in caption_styles.all_styles():
        project.captions = caption_styles.apply_style(project.captions, style_key)
    return project, preset_dir


def clip_layers(
    words: list[Word],
    hook_text: str,
    hook_seconds: float,
    duration: float,
    out_dir: Path,
    weights: dict[str, float] | None = None,
) -> ClipLayers | None:
    """
    Write the Studio-look files for one automatic clip into `out_dir` (None = no Studio look).
    `weights` = the creator's look scores from the Creator Playbook (winners picked more often).
    """
    chosen = pick_look(weights)
    look = _look(chosen)
    if look is None or chosen is None:
        return None
    project, preset_media = look
    p = make_plan(project)
    layers = ClipLayers(look=chosen.name)
    keyed = [captions.KeyedWord(text=w.text, start=w.start, end=w.end) for w in words]
    has_preset = bool(chosen.preset)

    # Captions in the chosen style (only when a style or a preset with captions was chosen)
    if (chosen.style or "classic") != "classic" or has_preset:
        (out_dir / "studio_captions.ass").write_text(captions.build_ass(keyed, project, p, duration), encoding="utf-8")
        layers.captions_ass = "studio_captions.ass"

    # Hook in the preset's headline look
    if has_preset and hook_text.strip():
        project.headline.text = hook_text.strip()
        img, _box = overlays.headline_image(project, p)
        if img is not None:
            img.save(out_dir / "studio_hook.png")
            layers.hook_png = "studio_hook.png"
            end = project.headline.end
            layers.hook_until = min(duration, end if end is not None else hook_seconds)

    # Watermark (the preset's logo is read from the project the preset was saved from)
    media = preset_media or out_dir
    wm = overlays.watermark_image(project, p, media) if has_preset else None
    if wm is not None:
        wm.save(out_dir / "studio_watermark.png")
        layers.watermark_png = "studio_watermark.png"

    # 3D emoji above caption lines (auto emoji of the style / preset)
    esize = int(project.captions.emoji_size * p.scale)
    ey = max(0, int(p.height * project.captions.y_pct / 100 - project.captions.size * p.scale * 0.75 - esize))
    for n, (a, b, ch) in enumerate(captions.emoji_events(keyed, project, duration)):
        pic = emoji.image(ch, esize)
        if pic is not None:
            name = f"studio_emoji_{n}.png"
            pic.save(out_dir / name)
            layers.emoji.append((a, b, name, (p.width - esize) // 2, ey))
    return layers
