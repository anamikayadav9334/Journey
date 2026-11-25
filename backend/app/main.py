"""FastAPI entry point. Serves /api, and the built frontend at / when present."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.api.rest import router as rest_router
from app.config import REPO_DIR, get_settings
from app.services.availability_cache import AvailabilityCache
from app.services.catalog import CatalogService
from app.services.holds import expiry_loop
from app.services.inventory import daily_refresh_loop

FRONTEND_DIST = REPO_DIR / "frontend" / "dist"


async def _warm_catalog(catalog: CatalogService) -> None:
    """Load the catalog at startup so the first guest turn doesn't pay for it."""
    try:
        await catalog.get()
    except Exception as exc:  # DB asleep/unreachable: first request will retry
        structlog.get_logger().warning("catalog_warmup_failed", error=str(exc))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    tasks: list[asyncio.Task] = []
    app.state.availability = AvailabilityCache()
    if get_settings().database_url:
        sm = db.get_sessionmaker()
        app.state.catalog = CatalogService(sm)
        tasks.append(asyncio.create_task(_warm_catalog(app.state.catalog)))
        tasks.append(asyncio.create_task(daily_refresh_loop(sm)))
        tasks.append(
            asyncio.create_task(expiry_loop(sm, app.state.availability, lambda: datetime.now(UTC)))
        )
    yield
    for t in tasks:
        t.cancel()
    await db.dispose_engine()


def create_app(frontend_dist: Path = FRONTEND_DIST) -> FastAPI:
    app = FastAPI(title="Journey", version="0.1.0", lifespan=lifespan)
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
