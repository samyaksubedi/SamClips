"""
api/routes/studio.py — the Studio editor's API (logic lives in services/studio/).

Projects
    GET    /api/studio/projects                    all projects (home page)
    POST   /api/studio/projects                    new: {path | source_id | clip_id, name?, import_from?, import_group?}
    POST   /api/studio/projects/upload             new from an uploaded video file (multipart)
    GET    /api/studio/projects/{id}               the project
    PUT    /api/studio/projects/{id}               save the whole project
    DELETE /api/studio/projects/{id}               delete it
    POST   /api/studio/projects/{id}/locate        {path} → the moved video's new place
    POST   /api/studio/projects/{id}/import        {from_id, group} → copy settings from another project
Editing
    GET    /api/studio/projects/{id}/video         the source video (seekable)
    GET    /api/studio/projects/{id}/filmstrip     timeline thumbnails (one picture)
    POST   /api/studio/projects/{id}/preview       unsaved project → geometry + overlay picture URLs
    GET    /api/studio/projects/{id}/preview/{f}   one overlay picture
    POST   /api/studio/projects/{id}/words         unsaved project → caption words (may run Whisper)
    POST   /api/studio/projects/{id}/media         upload a picture / music / .srt / outro (multipart)
    GET    /api/studio/projects/{id}/media/{f}     one media file
Export
    POST   /api/studio/projects/{id}/export        save + start exporting
    GET    /api/studio/projects/{id}/export        progress
    POST   /api/studio/projects/{id}/export/cancel stop it
    GET    /api/studio/projects/{id}/exports/{f}   play an exported file
    POST   /api/studio/projects/{id}/reveal        show the last export in Explorer
Post (same queue as automatic clips)
    GET    /api/studio/post-options                creators, joined campaigns, channels
    POST   /api/studio/projects/{id}/post/suggest  AI title / caption / hashtags
    POST   /api/studio/projects/{id}/post          export → clip → scheduled (or Review first)
Library
    GET    /api/studio/templates · POST /api/studio/templates/apply {key, project}
    GET    /api/studio/presets · POST /api/studio/presets {name, project} · POST /api/studio/presets/apply
    GET    /api/studio/fonts · GET /api/studio/fonts/{file}
    GET    /api/studio/library                     SamClips videos still on disk
"""

import hashlib
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from samclips.services.render import assets
from samclips.services.studio import (
    caption_styles,
    captions,
    emoji,
    export,
    geometry,
    kits,
    links,
    media,
    proxy,
    sfx,
    store,
    templates,
)
from samclips.services.studio.schemas import Project

router = APIRouter(prefix="/api/studio")


def _load(project_id: str) -> Project:
    """Load a project or answer 404."""
    try:
        return store.load(project_id)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, "Project not found") from exc


def _inside(path: Path, folder: Path) -> Path:
    """The file, if it really is inside `folder` (blocks ../ tricks), else 404."""
    try:
        resolved = path.resolve()
        resolved.relative_to(folder.resolve())
    except ValueError as exc:
        raise HTTPException(404, "Not found") from exc
    if not resolved.is_file():
        raise HTTPException(404, "Not found")
    return resolved


def _same(project_id: str, project: Project) -> Project:
    """A posted project must belong to the URL's project (and keep its id)."""
    project.id = project_id
    return project


# --------------------------------------------------------------------------- projects


class NewProject(BaseModel):
    """Body of POST /projects: exactly one of path / source_id / clip_id."""

    path: str | None = None
    source_id: int | None = None
    clip_id: int | None = None
    name: str = ""
    import_from: str | None = None  # project id, or "last" = the most recently changed project
    import_group: str = "everything"


@router.get("/projects")
def list_projects() -> list[dict]:
    """All projects, newest first."""
    return store.list_projects()


@router.post("/projects")
def create_project(body: NewProject) -> Project:
    """Create a project from a local file, a SamClips video, or a Review clip."""
    start = end = 0.0
    hook = ""
    source_id = None
    try:
        if body.clip_id is not None:
            info = media.from_clip(body.clip_id)
            video, source_id, start, end, hook = (
                info["video"],
                info["source_id"],
                info["start"],
                info["end"],
                info["hook"],
            )
            body.name = body.name or info["name"]
        elif body.source_id is not None:
            video, source_id = media.source_video(body.source_id), body.source_id
        elif body.path:
            video = Path(body.path.strip().strip('"'))
            if not video.is_file():
                raise FileNotFoundError(f"No file at {video}")
        else:
            raise HTTPException(400, "Choose a video first")
        project = store.create(video, body.name, source_id=source_id, start=start, end=end, hook=hook)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:  # ffprobe couldn't read it
        raise HTTPException(400, f"That file isn't a video SamClips can read: {exc}") from exc
    return _import_settings(project, body.import_from, body.import_group)


def _import_settings(project: Project, import_from: str | None, group: str) -> Project:
    """Copy settings from another project ("last" = the most recent one) right after creating."""
    return store.import_after_create(project, import_from, group)


@router.post("/projects/upload")
def upload_project(
    file: UploadFile = File(...), import_from: str | None = None, import_group: str = "everything"
) -> Project:
    """Create a project from a video uploaded from the browser (kept in <data>/studio/uploads)."""
    folder = store.uploads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / store.safe_name(file.filename or "video.mp4")
    n = 1
    while target.exists():
        target = folder / f"{target.stem} ({n}){target.suffix}"
        n += 1
    with target.open("wb") as fh:
        while chunk := file.file.read(4 * 1024 * 1024):
            fh.write(chunk)
    try:
        project = store.create(target, Path(file.filename or "video").stem)
    except RuntimeError as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(400, f"That file isn't a video SamClips can read: {exc}") from exc
    return _import_settings(project, import_from, import_group)


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict:
    """The project + whether its video is still where it was."""
    p = _load(project_id)
    return {"project": p, "source_missing": not Path(p.source.path).is_file()}


@router.put("/projects/{project_id}")
def save_project(project_id: str, project: Project) -> Project:
    """Save the whole project (the editor sends everything)."""
    _load(project_id)
    return store.save(_same(project_id, project))


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> dict:
    """Delete a project and its files."""
    _load(project_id)
    store.delete(project_id)
    return {"ok": True}


class PathIn(BaseModel):
    """A local file path."""

    path: str


@router.post("/projects/{project_id}/locate")
def locate_video(project_id: str, body: PathIn) -> Project:
    """Point the project at the video's new place (it was moved or renamed)."""
    video = Path(body.path.strip().strip('"'))
    if not video.is_file():
        raise HTTPException(404, f"No file at {video}")
    return store.replace_video(_load(project_id), video)


class ImportIn(BaseModel):
    """Copy settings from another project."""

    from_id: str
    group: str = "everything"


@router.post("/projects/{project_id}/import")
def import_settings(project_id: str, body: ImportIn) -> Project:
    """Copy a group of settings (everything / styling / music / branding) from another project."""
    target = _load(project_id)
    store.import_style(target, _load(body.from_id), body.group)
    return store.save(target)


# --------------------------------------------------------------------------- editing


@router.get("/projects/{project_id}/video")
def project_video(project_id: str, light: bool = False) -> FileResponse:
    """
    The source video (light=1: the 540p preview copy when it exists, for smooth scrubbing).
    FileResponse answers Range requests, so the player can seek.
    """
    p = _load(project_id)
    path = Path(p.source.path)
    if light and proxy.proxy_path(p).is_file():
        return FileResponse(proxy.proxy_path(p))
    if not path.is_file():
        raise HTTPException(404, "Video file missing")
    return FileResponse(path)


@router.get("/projects/{project_id}/filmstrip")
def project_filmstrip(project_id: str) -> FileResponse:
    """24 thumbnails across the whole video, in one picture (made once)."""
    p = _load(project_id)
    # One strip per video file (a "Locate file…" to another video makes a new strip)
    key = hashlib.sha1(p.source.path.encode()).hexdigest()[:10]
    out = store.project_dir(project_id) / "preview" / f"filmstrip_{key}.jpg"
    try:
        media.filmstrip(Path(p.source.path), p.source.duration, out)
    except Exception as exc:  # noqa: BLE001 - thumbnails are a nicety, never an error page
        raise HTTPException(404, f"No thumbnails: {exc}") from exc
    return FileResponse(out, headers={"Cache-Control": "max-age=86400"})


@router.post("/projects/{project_id}/preview")
def preview(project_id: str, project: Project) -> dict:
    """
    Geometry + overlay pictures for the CURRENT (maybe unsaved) settings, so the editor's
    live preview looks exactly like the export will.
    """
    _load(project_id)
    project = _same(project_id, project)
    folder = store.project_dir(project_id) / "preview"
    layers = export.render_layers(project, store.project_dir(project_id), folder)
    base = f"/api/studio/projects/{project_id}/preview/"
    urls = {k: (base + v if v and k != "headline_box" else None) for k, v in layers.items()}
    box = layers.get("headline_box")
    return {
        "plan": geometry.plan(project).to_dict(),
        "layers": urls,
        "headline_box": [int(v) for v in box.split(",")] if box else None,
    }


@router.get("/projects/{project_id}/preview/{name}")
def preview_file(project_id: str, name: str) -> FileResponse:
    """One overlay picture (names contain a hash → safe to cache)."""
    folder = store.project_dir(project_id) / "preview"
    return FileResponse(_inside(folder / name, folder), headers={"Cache-Control": "max-age=31536000"})


@router.post("/projects/{project_id}/words")
def caption_words(project_id: str, project: Project) -> list[dict]:
    """Caption words for the current trim / caption source (Whisper runs here when needed)."""
    _load(project_id)
    try:
        words = captions.caption_words(_same(project_id, project), store.project_dir(project_id))
    except Exception as exc:  # noqa: BLE001 - show the reason in the editor
        raise HTTPException(500, f"Could not make captions: {exc}") from exc
    # Each word also says which 3D emoji "auto emoji" would show for it (the preview draws them)
    return [{**w.model_dump(), "auto": emoji.for_word(w.text)} for w in words]


@router.post("/projects/{project_id}/media")
def upload_media(project_id: str, file: UploadFile = File(...)) -> dict:
    """Store a picture / music / .srt / outro file in the project; returns its stored name."""
    _load(project_id)

    def chunks():  # noqa: ANN202 - generator of bytes
        while chunk := file.file.read(1024 * 1024):
            yield chunk

    return {"name": store.save_media(project_id, file.filename or "file", chunks())}


@router.get("/projects/{project_id}/media/{name}")
def media_file(project_id: str, name: str) -> FileResponse:
    """One media file of the project."""
    folder = store.project_dir(project_id) / "media"
    return FileResponse(_inside(folder / name, folder))


# --------------------------------------------------------------------------- export


@router.post("/projects/{project_id}/export")
def start_export(project_id: str, project: Project) -> dict:
    """Save the project, then export it in the background."""
    _load(project_id)
    p = store.save(_same(project_id, project))
    return export.start_export(p, store.project_dir(project_id)).public()


@router.get("/projects/{project_id}/export")
def export_status(project_id: str) -> dict:
    """Progress of the latest export ({"status": "idle"} when none ran)."""
    return export.job_status(project_id) or {"status": "idle"}


@router.post("/projects/{project_id}/export/cancel")
def export_cancel(project_id: str) -> dict:
    """Stop the running export."""
    return {"cancelled": export.cancel(project_id)}


@router.post("/projects/{project_id}/autoframe")
def auto_frame(project_id: str, project: Project) -> dict:
    """Move the crop boxes onto the people in the used part (not saved — the editor saves)."""
    from samclips.services.studio import autoframe

    _load(project_id)
    framed, found = autoframe.autoframe(_same(project_id, project))
    return {"project": framed.model_dump(), "people": found}


# --------------------------------------------------------------------------- post (PLAN scaling I)


class PostIn(BaseModel):
    """Body of POST /projects/{id}/post: the export + where / how it goes out."""

    file: str = ""  # one of the project's exported files ("" = the latest export)
    channel_id: int | None = None
    platforms: list[str] = []
    creator_slug: str | None = None
    new_creator: str | None = None  # make a new creator right here
    campaign_id: int | None = None
    title: str = ""
    caption: str = ""
    hashtags: list[str] = []
    review_first: bool = False


class SuggestIn(BaseModel):
    """Body of POST /projects/{id}/post/suggest."""

    project: Project
    creator_name: str | None = None


def _export_file(project: Project, wanted: str) -> Path:
    """The exported file to post — only the project's own exports are accepted (no arbitrary paths)."""
    job = export.job_status(project.id) or {}
    known = [Path(p) for p in job.get("outputs") or []]
    folders = [store.project_dir(project.id) / "exports"]
    if project.export.folder:
        folders.append(Path(project.export.folder))
    if not wanted:  # latest export
        if not known:
            raise HTTPException(400, "Export the clip first")
        return known[0]
    path = Path(wanted)
    if path in known:
        return path
    for folder in folders:
        try:
            path.resolve().relative_to(folder.resolve())
            if path.is_file():
                return path
        except ValueError:
            continue
    raise HTTPException(400, "That file isn't one of this project's exports")


@router.get("/post-options")
def post_options() -> dict:
    """Creators, joined campaigns and channels for the Post panel."""
    from samclips.services.studio import post

    return post.options()


@router.post("/projects/{project_id}/post/suggest")
def post_suggest(project_id: str, body: SuggestIn) -> dict:
    """AI title / caption / hashtags for the clip (editable in the panel)."""
    from samclips.services.studio import post

    _load(project_id)
    try:
        return post.suggest(_same(project_id, body.project), store.project_dir(project_id), body.creator_name)
    except Exception as exc:  # noqa: BLE001 - AI down / limited → the panel says so, user types it
        raise HTTPException(503, f"No AI suggestion right now: {exc}") from exc


@router.post("/projects/{project_id}/post")
def post_clip(project_id: str, body: PostIn) -> dict:
    """The export becomes a normal clip → the shared queue (or Review first)."""
    from samclips.services.studio import post

    project = _load(project_id)
    file = _export_file(project, body.file)
    try:
        return post.add_to_queue(
            project, str(file), channel_id=body.channel_id, platforms=body.platforms or None,
            creator_slug=body.creator_slug, new_creator=body.new_creator, campaign_id=body.campaign_id,
            title=body.title, caption=body.caption, hashtags=body.hashtags, review_first=body.review_first,
        )  # fmt: skip
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/exports/{name}")
def exported_file(project_id: str, name: str) -> FileResponse:
    """An exported video in the project's exports folder (for the 'Open file' player)."""
    folder = store.project_dir(project_id) / "exports"
    return FileResponse(_inside(folder / name, folder))


@router.post("/projects/{project_id}/reveal")
def reveal(project_id: str) -> dict:
    """Show the last exported file in Explorer."""
    job = export.job_status(project_id)
    if not job or not job.get("output") or not Path(job["output"]).is_file():
        raise HTTPException(404, "Nothing exported yet")
    media.show_in_folder(Path(job["output"]))
    return {"ok": True}


# --------------------------------------------------------------------------- templates, presets, fonts, library


@router.get("/templates")
def list_templates() -> list[dict]:
    """Built-in whole-video templates."""
    return templates.list_templates()


class TemplateIn(BaseModel):
    """Apply a template / preset to the (unsaved) project."""

    key: str
    project: Project


@router.post("/templates/apply")
def apply_template(body: TemplateIn) -> Project:
    """The project with the template's settings applied (not saved yet — the editor saves)."""
    if body.key not in templates.TEMPLATES:
        raise HTTPException(404, "Unknown template")
    return templates.apply_template(body.project, body.key)


@router.get("/presets")
def list_presets() -> list[dict]:
    """Saved style presets."""
    return store.list_presets()


class PresetIn(BaseModel):
    """Save the project's look under a name."""

    name: str
    project: Project


@router.post("/presets")
def save_preset(body: PresetIn) -> dict:
    """Save a style preset."""
    if not body.name.strip():
        raise HTTPException(400, "Give the preset a name")
    return {"key": store.save_preset(body.name.strip(), body.project)}


@router.post("/presets/apply")
def apply_preset(body: TemplateIn) -> Project:
    """The project with a saved preset applied (crop boxes kept)."""
    try:
        return store.apply_preset(body.project, body.key)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Preset not found") from exc


@router.get("/fonts")
def list_fonts() -> list[dict]:
    """Fonts the editor can use (downloaded on first use) with a URL for the browser preview."""
    assets.ensure_fonts()
    out = []
    for family in assets.FONTS:
        path = assets.font_file(family)
        out.append({"family": family, "url": f"/api/studio/fonts/{path.name}" if path else None})
    return out


@router.get("/fonts/{name}")
def font_file(name: str) -> FileResponse:
    """One font file (so the browser preview uses the same fonts as the export)."""
    folder = assets.fonts_dir()
    return FileResponse(_inside(folder / name, folder), headers={"Cache-Control": "max-age=31536000"})


@router.get("/library")
def library() -> list[dict]:
    """SamClips videos that are still on disk."""
    return media.library()


# --------------------------------------------------------------------------- YIZERGE 1.4 extras


@router.get("/projects/{project_id}/proxy")
def proxy_status(project_id: str) -> dict:
    """State of the light preview copy (none / making / ready / error + progress)."""
    return proxy.status(_load(project_id))


@router.post("/projects/{project_id}/proxy")
def proxy_start(project_id: str) -> dict:
    """Start making the light preview copy."""
    return proxy.start(_load(project_id))


@router.get("/caption-styles")
def list_caption_styles() -> list[dict]:
    """The 66 ready-made caption styles."""
    return caption_styles.list_styles()


class StyleIn(BaseModel):
    """Apply a caption style to the (unsaved) project."""

    key: str
    project: Project


@router.post("/caption-styles/apply")
def apply_caption_style(body: StyleIn) -> Project:
    """The project with the caption style applied (not saved yet)."""
    if body.key not in caption_styles.all_styles():
        raise HTTPException(404, "Unknown caption style")
    return caption_styles.apply_to_project(body.project, body.key)


@router.get("/kits")
def list_kits() -> list[dict]:
    """Saved brand kits."""
    return kits.list_kits()


@router.post("/kits")
def save_kit(body: PresetIn) -> dict:
    """Save the project's branding as a brand kit."""
    if not body.name.strip():
        raise HTTPException(400, "Give the brand kit a name")
    return {"key": kits.save_kit(body.name.strip(), body.project)}


@router.post("/kits/apply")
def apply_kit(body: StyleIn) -> Project:
    """The project with a brand kit applied (its pictures are copied into the project)."""
    try:
        return kits.apply_kit(body.project, body.key)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Brand kit not found") from exc


@router.delete("/kits/{key}")
def delete_kit(key: str) -> dict:
    """Delete a brand kit."""
    kits.delete_kit(key)
    return {"ok": True}


@router.get("/sfx")
def list_sfx() -> list[str]:
    """Built-in sound effects."""
    return sfx.NAMES


@router.get("/sfx/{name}")
def sfx_file(name: str) -> FileResponse:
    """A built-in sound (to listen to it in the editor)."""
    try:
        return FileResponse(sfx.builtin(name), media_type="audio/wav")
    except KeyError as exc:
        raise HTTPException(404, "Unknown sound") from exc


@router.get("/emoji")
def emoji_picker() -> list[str]:
    """The emoji offered in the editor's picker (their pictures are fetched in the background once)."""
    emoji.prefetch_picker()
    return emoji.PICKER


@router.get("/emoji/{codepoints}.png")
def emoji_png(codepoints: str) -> FileResponse:
    """One 3D emoji picture, by its code points in hex ("1f525" or "2764")."""
    try:
        ch = "".join(chr(int(c, 16)) for c in codepoints.split("-"))
    except ValueError as exc:
        raise HTTPException(404, "Bad emoji") from exc
    path = emoji.file_for(ch)
    if path is None:
        raise HTTPException(404, "Emoji not available")
    return FileResponse(path, headers={"Cache-Control": "max-age=31536000"})


# --------------------------------------------------------------------------- paste a link


class LinkIn(BaseModel):
    """Download a video from a link and open it as a new project."""

    url: str
    name: str = ""
    import_from: str | None = None
    import_group: str = "everything"


@router.post("/links")
def start_link(body: LinkIn) -> dict:
    """Start downloading the link (poll GET /links/{id}; it gives the project id when ready)."""
    try:
        return links.start(body.url, body.name, body.import_from, body.import_group).public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/links/{download_id}")
def link_status(download_id: str) -> dict:
    """Progress of a link download."""
    st = links.status(download_id)
    if st is None:
        raise HTTPException(404, "Unknown download")
    return st
