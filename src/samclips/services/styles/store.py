"""
styles/store.py — load and merge layered Style Templates.

Layers (each optional, later ones win):
    default                       built into the code (styles/schemas.py defaults)
    niche/<name>.json             e.g. niche/gta.json      — the general look of a niche
    creator/<name>.json           e.g. creator/ishowspeed.json — one creator's look
(Campaign and platform layers come with the campaign scout in Phase 4.)

Where layer files live (your own files override the built-in ones with the same name):
    built-in:  src/samclips/assets/templates/<kind>/<name>.json
    yours:     C:\\SamClipsData\\templates\\<kind>\\<name>.json   (the Viral Indexer writes here)

A layer only contains the fields it changes, e.g. {"captions": {"font": "Bangers"}}.
"""

import json
import logging
from pathlib import Path
from typing import Any

from samclips import paths
from samclips.services.styles.schemas import StyleTemplate

log = logging.getLogger(__name__)

# Layer kinds in the order they are applied
KINDS = ("niche", "creator")
BUILTIN_DIR = Path(__file__).resolve().parents[2] / "assets" / "templates"


def user_dir() -> Path:
    """Folder for your own / generated template layers."""
    return paths.data_dir() / "templates"


def _slug(name: str) -> str:
    """'IShowSpeed' / 'GTA 6' → 'ishowspeed' / 'gta_6' (file-name friendly)."""
    return "".join(ch if ch.isalnum() else "_" for ch in name.strip().lower()).strip("_")


def layer_path(kind: str, name: str) -> Path | None:
    """The file for a layer: your folder first, then the built-in one. None if neither exists."""
    for base in (user_dir(), BUILTIN_DIR):
        candidate = base / kind / f"{_slug(name)}.json"
        if candidate.exists():
            return candidate
    return None


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge nested dicts: values in `override` win; nested dicts are merged key by key."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def get_template(niche: str | None = None, creator: str | None = None) -> StyleTemplate:
    """
    Build the final template for a video: defaults ← niche layer ← creator layer.
    Missing layers are simply skipped.
    """
    data = StyleTemplate().model_dump()
    names = []
    # Apply each layer that exists, in order
    for kind, name in (("niche", niche), ("creator", creator)):
        if not name:
            continue
        path = layer_path(kind, name)
        if path is None:
            log.info("No %s template '%s' yet — skipping that layer", kind, name)
            continue
        layer = json.loads(path.read_text(encoding="utf-8"))
        layer.pop("name", None)  # the final name is built from the layers below
        data = deep_merge(data, layer)
        names.append(f"{kind}:{_slug(name)}")
    data["name"] = "+".join(["default", *names])
    # Validation catches typos in layer files (unknown values raise a clear error)
    return StyleTemplate.model_validate(data)


def list_layers() -> dict[str, list[str]]:
    """All available layer names per kind (built-in + yours)."""
    found: dict[str, set[str]] = {kind: set() for kind in KINDS}
    for base in (BUILTIN_DIR, user_dir()):
        for kind in KINDS:
            folder = base / kind
            if folder.is_dir():
                found[kind].update(p.stem for p in folder.glob("*.json"))
    return {kind: sorted(names) for kind, names in found.items()}


def save_layer(kind: str, name: str, layer: dict[str, Any]) -> Path:
    """Write a layer file into your templates folder (used by the Viral Indexer in 2d)."""
    if kind not in KINDS:
        raise ValueError(f"Unknown template kind '{kind}' (use one of {KINDS})")
    # Validate by merging onto defaults first, so a broken layer is never saved
    StyleTemplate.model_validate(deep_merge(StyleTemplate().model_dump(), layer))
    path = user_dir() / kind / f"{_slug(name)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(layer, indent=2), encoding="utf-8")
    return path
