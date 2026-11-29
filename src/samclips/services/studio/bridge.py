"""
studio/bridge.py — Studio looks for the AUTOMATIC clipper (PLAN Studio item 17).

Two settings (Settings page → Captions, or Telegram /settings):
    auto_caption_style   one of the 66 caption styles ("classic" = the clipper's own captions)
    auto_studio_preset   a saved Studio preset: its captions, headline look (for the hook),
                         watermark and auto emoji are used on every automatic clip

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


def active() -> bool:
    """Is a Studio look switched on for automatic clips?"""
    s = get_settings()
    return (s.auto_caption_style or "classic") != "classic" or bool(s.auto_studio_preset)


def _look() -> tuple[Project, Path | None] | None:
    """
    A 1080×1920 project carrying the chosen preset + caption style, and the folder holding the
    preset's pictures (None = nothing chosen).
    """
    s = get_settings()
    style_key = s.auto_caption_style or "classic"
    preset = (s.auto_studio_preset or "").strip()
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
    words: list[Word], hook_text: str, hook_seconds: float, duration: float, out_dir: Path
) -> ClipLayers | None:
    """Write the Studio-look files for one automatic clip into `out_dir` (None = no Studio look)."""
    look = _look()
    if look is None:
        return None
    project, preset_media = look
    p = make_plan(project)
    layers = ClipLayers()
    s = get_settings()
    keyed = [captions.KeyedWord(text=w.text, start=w.start, end=w.end) for w in words]

    # Captions in the chosen style (only when a style or a preset with captions was chosen)
    if (s.auto_caption_style or "classic") != "classic" or s.auto_studio_preset:
        (out_dir / "studio_captions.ass").write_text(captions.build_ass(keyed, project, p, duration), encoding="utf-8")
        layers.captions_ass = "studio_captions.ass"

    # Hook in the preset's headline look
    if s.auto_studio_preset and hook_text.strip():
        project.headline.text = hook_text.strip()
        img, _box = overlays.headline_image(project, p)
        if img is not None:
            img.save(out_dir / "studio_hook.png")
            layers.hook_png = "studio_hook.png"
            end = project.headline.end
            layers.hook_until = min(duration, end if end is not None else hook_seconds)

    # Watermark (the preset's logo is read from the project the preset was saved from)
    media = preset_media or out_dir
    wm = overlays.watermark_image(project, p, media) if s.auto_studio_preset else None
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
