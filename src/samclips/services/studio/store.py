"""
studio/store.py — Studio projects on disk.

    <data>/studio/<id>/project.json   the project (schemas.Project)
    <data>/studio/<id>/media/         files the user added (pictures, music, .srt, outro, uploads)
    <data>/studio/<id>/exports/       finished videos (unless another folder is chosen)
    <data>/studio/<id>/preview/       overlay pictures for the editor's live preview
    <data>/studio/<id>/work/          temporary export files
    <data>/studio/presets/<name>.json saved style presets (schemas.Style)
"""

import json
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from samclips import paths
from samclips.core import ffmpeg
from samclips.services.studio.schemas import CropBox, Project, SourceVideo, Style, Trim, output_length

# Style groups that "Import settings from last project" can copy
IMPORT_GROUPS = {
    "everything": [
        "texts",
        "framing",
        "backdrop",
        "frame",
        "headline",
        "captions",
        "card",
        "watermark",
        "music",
        "outro",
        "export",
    ],
    "styling": ["captions", "headline", "backdrop", "frame", "card"],
    "music": ["music", "outro"],
    "branding": ["watermark", "outro"],
}


def studio_dir() -> Path:
    """Root folder of all Studio data."""
    return paths.data_dir() / "studio"


def project_dir(project_id: str) -> Path:
    """Folder of one project (the id is checked so URLs can't point outside the Studio folder)."""
    if not re.fullmatch(r"[a-f0-9]{8,32}", project_id or ""):
        raise ValueError("Bad project id")
    return studio_dir() / project_id


def _now() -> str:
    """Current time as ISO text (UTC)."""
    return datetime.now(UTC).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- projects


def save(project: Project) -> Project:
    """Write the project file (and stamp the update time)."""
    project.updated_at = _now()
    folder = project_dir(project.id)
    (folder / "media").mkdir(parents=True, exist_ok=True)
    tmp = folder / "project.json.tmp"
    tmp.write_text(project.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(folder / "project.json")  # replace = never a half-written project file
    return project


def load(project_id: str) -> Project:
    """Read a project (FileNotFoundError when it doesn't exist)."""
    path = project_dir(project_id) / "project.json"
    if not path.is_file():
        raise FileNotFoundError(f"Project {project_id} not found")
    return Project.model_validate_json(path.read_text(encoding="utf-8"))


def list_projects() -> list[dict]:
    """All projects, most recently changed first (for the Studio home page)."""
    out = []
    root = studio_dir()
    if not root.is_dir():
        return out
    for folder in root.iterdir():
        f = folder / "project.json"
        if not f.is_file():
            continue
        try:
            p = Project.model_validate_json(f.read_text(encoding="utf-8"))
        except ValueError:
            continue  # a broken file shouldn't hide the other projects
        exports = sorted((folder / "exports").glob("*.mp4")) if (folder / "exports").is_dir() else []
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "updated_at": p.updated_at,
                "source_name": p.source.name,
                "source_missing": bool(p.source.path) and not Path(p.source.path).is_file(),
                "duration": round(output_length(p), 2),
                "aspect": p.framing.aspect,
                "layout": p.framing.layout,
                "exports": len(exports),
            }
        )
    return sorted(out, key=lambda d: d["updated_at"] or "", reverse=True)


def delete(project_id: str) -> None:
    """Delete a project folder with everything in it (exports in another folder stay)."""
    folder = project_dir(project_id)
    # A video downloaded for this project (studio/downloads/…) goes too; your own files never do
    try:
        video = Path(load(project_id).source.path).resolve()
        downloads = (studio_dir() / "downloads").resolve()
        if video.is_relative_to(downloads):
            shutil.rmtree(video.parent, ignore_errors=True)
    except (FileNotFoundError, ValueError, OSError):
        pass
    if folder.is_dir():
        shutil.rmtree(folder)


def _probe_source(path: Path) -> SourceVideo:
    """Read the video's facts with ffprobe."""
    info = ffmpeg.probe(path)
    return SourceVideo(
        path=str(path), name=path.name, width=info.width, height=info.height,
        duration=round(info.duration, 3), fps=info.fps, has_audio=info.has_audio,
    )  # fmt: skip


def default_crops(src: SourceVideo) -> list[CropBox]:
    """Starting crop boxes: solo in the middle, split/trio side by side (the usual 2-person podcast)."""
    portrait_w = min(1.0, (src.height * 9 / 16) / max(1, src.width))
    return [
        CropBox(x=max(0.0, 0.5 - portrait_w / 2), y=0.0, w=portrait_w),
        CropBox(x=0.0, y=0.0, w=0.5),
        CropBox(x=0.5, y=0.0, w=0.5),
        CropBox(x=0.25, y=0.25, w=0.5),  # 4th box: quad layout
    ]


def create(
    video: Path,
    name: str = "",
    *,
    source_id: int | None = None,
    start: float = 0.0,
    end: float = 0.0,
    style: Style | None = None,
    hook: str = "",
) -> Project:
    """
    New project for a video file. `style` = settings copied from a preset / the last project;
    start/end = an initial trim (e.g. a SamClips moment); hook = initial headline text.
    """
    src = _probe_source(video)
    src.source_id = source_id
    project = Project(**(style.model_dump() if style else {}))
    project.id = uuid.uuid4().hex[:12]
    project.name = name or video.stem
    project.created_at = _now()
    project.source = src
    # Long videos (streams, podcasts) start with a 60 s selection, so captions and playback stay quick
    if not end and src.duration > 180:
        end = start + 60
    project.trim = Trim(start=max(0.0, start), end=min(end, src.duration) if end else 0.0)
    # Crop boxes depend on the video's shape → always fresh for a new video
    project.framing.crops = default_crops(src)
    if hook:
        project.headline.text = hook
    return save(project)


def replace_video(project: Project, video: Path) -> Project:
    """Point a project at another video file (the 'Locate file…' fix for a moved video)."""
    # Keep the link to the SamClips source (its transcript) — only the file's place changed
    source_id = project.source.source_id
    project.source = _probe_source(video)
    project.source.source_id = source_id
    return save(project)


def import_style(target: Project, source: Project, group: str) -> Project:
    """Copy one group of settings (see IMPORT_GROUPS) from another project."""
    for key in IMPORT_GROUPS.get(group, []):
        if key == "framing":
            # Keep the target's own crop boxes (they belong to its video)
            crops = target.framing.crops
            setattr(target, key, getattr(source, key).model_copy(deep=True))
            target.framing.crops = crops
        else:
            setattr(target, key, getattr(source, key).model_copy(deep=True))
    # Media files the copied settings point to come along
    _copy_media(source, target)
    return target


def import_after_create(project: Project, import_from: str | None, group: str) -> Project:
    """Copy settings from another project ("last" = the most recent one) into a new project."""
    if not import_from:
        return project
    if import_from == "last":
        others = [p for p in list_projects() if p["id"] != project.id]
        if not others:
            return project
        import_from = others[0]["id"]
    try:
        import_style(project, load(import_from), group)
    except (FileNotFoundError, ValueError):
        return project
    return save(project)


def _copy_media(source: Project, target: Project) -> None:
    """Copy media files referenced by the settings from one project folder to the other."""
    names = {source.backdrop.image, source.card.avatar, source.watermark.image, source.music.file,
             source.outro.file, source.outro.logo, source.captions.srt}  # fmt: skip
    src_media, dst_media = project_dir(source.id) / "media", project_dir(target.id) / "media"
    dst_media.mkdir(parents=True, exist_ok=True)
    for n in filter(None, names):
        if (src_media / n).is_file() and not (dst_media / n).exists():
            shutil.copy2(src_media / n, dst_media / n)


# --------------------------------------------------------------------------- media files


def safe_name(filename: str) -> str:
    """A file name that is safe on disk (no folders, no odd characters)."""
    base = Path(filename or "file").name
    stem, suffix = Path(base).stem, Path(base).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9 _.-]+", "_", stem).strip(" .") or "file"
    return f"{stem[:80]}{suffix[:10]}"


def save_media(project_id: str, filename: str, chunks) -> str:  # noqa: ANN001 - iterable of bytes
    """Store an uploaded file in the project's media folder; returns the stored file name."""
    folder = project_dir(project_id) / "media"
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_name(filename)
    target = folder / name
    n = 1
    while target.exists():
        target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    with target.open("wb") as fh:
        for chunk in chunks:
            fh.write(chunk)
    return target.name


def uploads_dir() -> Path:
    """Where whole videos uploaded from the browser are kept."""
    return studio_dir() / "uploads"


# --------------------------------------------------------------------------- presets


def presets_dir() -> Path:
    """Folder with saved style presets."""
    return studio_dir() / "presets"


def save_preset(name: str, project: Project) -> str:
    """Save the project's look as a named preset (media files are copied next to it)."""
    folder = presets_dir()
    folder.mkdir(parents=True, exist_ok=True)
    clean = safe_name(name).replace(".", "_") or "preset"
    style = Style(**{k: getattr(project, k) for k in Style.model_fields})
    (folder / f"{clean}.json").write_text(
        json.dumps({"name": name, "from_project": project.id, "style": style.model_dump()}, indent=2), encoding="utf-8"
    )
    return clean


def list_presets() -> list[dict]:
    """Saved presets: [{key, name}]."""
    folder = presets_dir()
    if not folder.is_dir():
        return []
    out = []
    for f in sorted(folder.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            out.append({"key": f.stem, "name": data.get("name", f.stem)})
        except ValueError:
            continue
    return out


def apply_preset(project: Project, key: str) -> Project:
    """Apply a saved preset's look to the project (crop boxes stay)."""
    f = presets_dir() / f"{safe_name(key)}.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    style = Style.model_validate(data["style"])
    crops = project.framing.crops
    for k in Style.model_fields:
        setattr(project, k, getattr(style, k))
    project.framing.crops = crops
    # The preset's pictures / music live in the project it was saved from
    origin = data.get("from_project")
    if origin:
        try:
            _copy_media(load(origin), project)
        except (FileNotFoundError, ValueError):
            pass  # that project was deleted → the files are gone, settings still apply
    return project
