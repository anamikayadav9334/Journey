"""FastAPI entry point. Serves /api, and the built frontend at / when present."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.rest import router as rest_router
from app.config import REPO_DIR

FRONTEND_DIST = REPO_DIR / "frontend" / "dist"


def create_app(frontend_dist: Path = FRONTEND_DIST) -> FastAPI:
    app = FastAPI(title="Journey", version="0.1.0")
    app.include_router(rest_router, prefix="/api")

    if frontend_dist.is_dir():
        dist_root = frontend_dist.resolve()
        index = dist_root / "index.html"
        if (dist_root / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist_root / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:  # sync: runs in threadpool (file checks)
            # Unknown /api and /ws paths must 404, not return the SPA.
            if path.startswith(("api/", "ws/")):
                raise HTTPException(status_code=404)
            candidate = (dist_root / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist_root):
                return FileResponse(candidate)
            return FileResponse(index)

    return app


app = create_app()
