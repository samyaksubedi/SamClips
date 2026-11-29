"""
studio/kits.py — brand kits: one client's / channel's branding, applied in one click.

A kit holds: name + handle + profile picture + verified tick, accent colour, caption highlight
colour, the watermark (badge / logo, size, place) and the outro (picture, text, colours).
Saved in <data>/studio/kits/<key>/kit.json with its pictures next to it.
"""

import json
import shutil
from pathlib import Path

from samclips.services.studio import store
from samclips.services.studio.schemas import Outro, Project, Watermark


def kits_dir() -> Path:
    """Folder with all brand kits."""
    return store.studio_dir() / "kits"


def save_kit(name: str, project: Project) -> str:
    """Save the project's branding as a kit; returns the kit's key."""
    key = store.safe_name(name).replace(".", "_").replace(" ", "_").lower() or "kit"
    folder = kits_dir() / key
    folder.mkdir(parents=True, exist_ok=True)
    media = store.project_dir(project.id) / "media"
    # Copy the pictures the branding uses into the kit
    for fname in {project.card.avatar, project.watermark.image, project.outro.logo} - {""}:
        if (media / fname).is_file():
            shutil.copy2(media / fname, folder / fname)
    kit = {
        "name": name,
        "identity": {k: getattr(project.card, k) for k in ("name", "handle", "avatar", "verified", "accent")},
        "highlight": project.captions.highlight,
        "watermark": project.watermark.model_dump(),
        "outro": project.outro.model_dump(),
    }
    (folder / "kit.json").write_text(json.dumps(kit, indent=2), encoding="utf-8")
    return key


def list_kits() -> list[dict]:
    """All kits: [{key, name, accent, handle}]."""
    root = kits_dir()
    if not root.is_dir():
        return []
    out = []
    for folder in sorted(root.iterdir()):
        f = folder / "kit.json"
        if f.is_file():
            data = json.loads(f.read_text(encoding="utf-8"))
            ident = data.get("identity", {})
            out.append({"key": folder.name, "name": data.get("name", folder.name),
                        "accent": ident.get("accent", "#FF3B30"), "handle": ident.get("handle", "")})  # fmt: skip
    return out


def apply_kit(project: Project, key: str) -> Project:
    """Put a kit's branding on the project (and copy its pictures into the project's media)."""
    folder = kits_dir() / store.safe_name(key)
    data = json.loads((folder / "kit.json").read_text(encoding="utf-8"))
    for k, v in data.get("identity", {}).items():
        setattr(project.card, k, v)
    if data.get("highlight"):
        project.captions.highlight = data["highlight"]
    if data.get("watermark"):
        project.watermark = Watermark.model_validate(data["watermark"])
    if data.get("outro"):
        project.outro = Outro.model_validate(data["outro"])
    media = store.project_dir(project.id) / "media"
    media.mkdir(parents=True, exist_ok=True)
    for f in folder.iterdir():
        if f.name != "kit.json" and not (media / f.name).exists():
            shutil.copy2(f, media / f.name)
    return project


def delete_kit(key: str) -> None:
    """Remove a kit."""
    folder = kits_dir() / store.safe_name(key)
    if folder.is_dir():
        shutil.rmtree(folder)
