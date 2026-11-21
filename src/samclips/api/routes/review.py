"""
api/routes/review.py — the Review page and its actions.

    GET  /                       page with: "new video" form, sources progress, clip cards
    POST /sources                queue a new link for the worker
    POST /clips/{id}/approve     mark a clip approved
    POST /clips/{id}/reject      mark a clip rejected (with a reason)
    GET  /api/clips              same data as JSON
"""

from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from samclips import paths
from samclips.core.db import session_scope
from samclips.core.models import Clip, Moment, Source

router = APIRouter()

# HTML templates live next to this package in api/templates/
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))

# Filter values the page understands
_STATUS_FILTERS = ("pending_review", "approved", "rejected", "failed", "all")


def _media_url(file_path: str | None) -> str | None:
    """Turn C:\\SamClipsData\\clips\\12\\clip.mp4 into /media/12/clip.mp4 for the browser."""
    if not file_path:
        return None
    rel = Path(file_path).resolve().relative_to(paths.clips_dir().resolve())
    return "/media/" + rel.as_posix()


def _load_clips(status: str) -> list[dict]:
    """Read clips (+ their moment and source) from the DB as plain dicts for the template/JSON."""
    with session_scope() as s:
        query = (
            select(Clip, Moment, Source)
            .join(Moment, Clip.moment_id == Moment.id)
            .join(Source, Moment.source_id == Source.id)
            .order_by(Moment.score.desc(), Clip.id.desc())
        )
        if status != "all":
            query = query.where(Clip.status == status)
        rows = s.execute(query.limit(200)).all()

        # Convert to dicts while the session is open
        return [
            {
                "id": c.id,
                "status": c.status,
                "duration": c.duration_sec,
                "error": c.error,
                "reject_reason": c.reject_reason,
                "url": _media_url(c.file_path),
                "hook": m.hook,
                "title": m.title,
                "caption": m.caption,
                "hashtags": m.hashtags or [],
                "reason": m.reason,
                "score": m.score,
                "picked_by": m.picked_by,
                "start": m.start_sec,
                "end": m.end_sec,
                "cold_open": m.teaser_start is not None,
                "source_id": src.id,
                "source_title": src.title or src.url,
            }
            for c, m, src in rows
        ]


def _load_sources() -> list[dict]:
    """Latest sources with their pipeline status (shows progress on the page)."""
    with session_scope() as s:
        rows = s.scalars(select(Source).order_by(Source.id.desc()).limit(10)).all()
        return [{"id": r.id, "title": r.title or r.url, "status": r.status, "error": r.error} for r in rows]


@router.get("/")
def review_page(request: Request, status: str = "pending_review"):  # noqa: ANN201
    """Render the Review page."""
    # Unknown filter values fall back to the default
    if status not in _STATUS_FILTERS:
        status = "pending_review"
    return templates.TemplateResponse(
        request,
        "review.html",
        {"clips": _load_clips(status), "sources": _load_sources(), "status": status, "filters": _STATUS_FILTERS},
    )


@router.post("/sources")
def add_source(url: str = Form(...), count: int = Form(5)) -> RedirectResponse:
    """Queue a new video link; the worker (`samclips worker`) processes it."""
    from samclips.services.pipeline import queue_source

    queue_source(url.strip(), count)
    # 303 = "go back to the page with a GET" after a form POST
    return RedirectResponse("/legacy/", status_code=303)


@router.post("/clips/{clip_id}/approve")
def approve_clip(clip_id: int) -> RedirectResponse:
    """Approve a clip (legacy page: only marks it approved; the dashboard / Telegram also schedule posts)."""
    _set_clip_status(clip_id, "approved")
    return RedirectResponse("/legacy/", status_code=303)


@router.post("/clips/{clip_id}/reject")
def reject_clip(clip_id: int, reason: str = Form("")) -> RedirectResponse:
    """Reject a clip; the reason goes into Claude's prompt for this creator's next videos ("avoid similar")."""
    _set_clip_status(clip_id, "rejected", reason.strip() or None)
    return RedirectResponse("/legacy/", status_code=303)


@router.get("/api/clips")
def clips_json(status: str = "all") -> list[dict]:
    """JSON list of clips (for scripts / the future dashboard)."""
    return _load_clips(status if status in _STATUS_FILTERS else "all")


def _set_clip_status(clip_id: int, status: str, reason: str | None = None) -> None:
    """Update one clip's review status, 404 if it doesn't exist."""
    with session_scope() as s:
        clip = s.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, f"Clip {clip_id} not found")
        clip.status = status
        clip.reject_reason = reason
