"""
api/app.py — builds the FastAPI application.

    /              the React dashboard (built files from web/dist)
    /api/...       JSON API used by the dashboard (routes/dashboard.py)
    /media/...     rendered clip files (so the browser can play them)
    /legacy/       the old Phase 1 HTML review page (kept as a fallback)

If the dashboard hasn't been built yet (`npm run build` in web/), / shows the legacy page.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from samclips import __version__, paths
from samclips.api.routes import dashboard, review, settings, stats, studio
from samclips.config import PROJECT_ROOT
from samclips.core.db import init_db
from samclips.core.logging import setup_logging

# Where `npm run build` puts the dashboard
WEB_DIST = PROJECT_ROOT / "web" / "dist"


def create_app() -> FastAPI:
    """App factory (uvicorn calls this with --factory)."""
    # Same startup as the CLI: logging, folders, tables
    setup_logging()
    paths.ensure_dirs()
    init_db()

    app = FastAPI(title="SamClips", version=__version__)

    # JSON API for the dashboard + the old HTML page under /legacy
    app.include_router(dashboard.router)
    app.include_router(stats.router)  # Stats page + pause/resume (PLAN 6h)
    app.include_router(settings.router)  # Settings page (also /settings in Telegram)
    app.include_router(studio.router)  # Studio: the manual editor (PLAN "Studio — manual editor")
    app.include_router(review.router, prefix="/legacy")

    # Telegram review buttons (Approve / Reject / Re-render) are handled while the API runs
    from samclips.services.notify.review_bot import start_bot_thread

    start_bot_thread()

    # Serve C:\SamClipsData\clips\ at /media so <video> tags can stream the clips
    app.mount("/media", StaticFiles(directory=paths.clips_dir()), name="media")
    # Creator profile pictures (services/avatars.py)
    (paths.data_dir() / "avatars").mkdir(parents=True, exist_ok=True)
    app.mount("/avatars", StaticFiles(directory=paths.data_dir() / "avatars"), name="avatars")
    # Campaign card pictures, saved locally by Campaign Scout (services/scout/pictures.py)
    (paths.data_dir() / "campaign_images").mkdir(parents=True, exist_ok=True)
    app.mount("/campaign-images", StaticFiles(directory=paths.data_dir() / "campaign_images"), name="campaign-images")

    if (WEB_DIST / "index.html").exists():
        # Built JS/CSS files
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        # Any other path → index.html, so React Router can handle /review, /videos, ...
        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> FileResponse:
            candidate = WEB_DIST / full_path
            if full_path and candidate.is_file() and _inside(candidate, WEB_DIST):
                return FileResponse(candidate)
            return FileResponse(WEB_DIST / "index.html")
    else:
        # Dashboard not built yet → send people to the legacy page
        @app.get("/", include_in_schema=False)
        def root() -> RedirectResponse:
            return RedirectResponse("/legacy/")

    return app


def _inside(path: Path, folder: Path) -> bool:
    """True if `path` is inside `folder` (blocks ../ tricks in URLs)."""
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False
