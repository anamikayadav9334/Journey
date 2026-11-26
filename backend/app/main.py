"""FastAPI entry point (D17): /api (REST), /ws (WebSockets), built frontend at /.

Startup builds everything once (single worker, D4): DB engine, catalog cache, LLM client,
pipeline, session guard, WebSocket registry, and the background jobs:
  inventory top-up (daily) · hold expiry (60 s) · idle-session close (60 s) ·
  retention purge (daily) · admin metrics tick (10 s)
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api import errors
from app.api.admin import handoff_loop, metrics_loop
from app.api.admin import router as admin_router
from app.api.dev import router as dev_router
from app.api.rest import router as rest_router
from app.api.state import AppState
from app.api.ws import router as ws_router
from app.config import BACKEND_DIR, REPO_DIR, Settings, get_settings
from app.core.pipeline import Pipeline
from app.db import make_engine
from app.observability.logging import configure_logging
from app.services.holds import expiry_loop
from app.services.inventory import daily_refresh_loop
from app.services.retention import retention_loop
from app.services.runtime import build_services
from app.services.sessions import SessionGuard

FRONTEND_DIST = REPO_DIR / "frontend" / "dist"
STATIC_DIR = BACKEND_DIR / "static"
log = structlog.get_logger()

LLMFactory = Callable[[async_sessionmaker], object]


def create_app(
    frontend_dist: Path = FRONTEND_DIST,
    *,
    settings: Settings | None = None,
    llm_factory: LLMFactory | None = None,
    background: bool = True,
) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg = settings or get_settings()
        if cfg.app_env != "test":
            configure_logging()
        tasks: list[asyncio.Task] = []
        engine = None
        if cfg.database_url:
            engine = make_engine(cfg.database_url)
            sm = async_sessionmaker(engine, expire_on_commit=False)
            llm = llm_factory(sm) if llm_factory else None
            services = await build_services(cfg, sm, llm=llm)
            guard = SessionGuard(
                sm,
                cap=cfg.session_cap,
                idle_min=cfg.session_idle_close_min,
                secret=cfg.ip_hash_secret,
            )
            st = AppState(services=services, pipeline=Pipeline(services), guard=guard)
            app.state.journey = st
            if background:
                clock = services.clock
                tasks += [
                    asyncio.create_task(daily_refresh_loop(sm)),
                    asyncio.create_task(expiry_loop(sm, services.availability, clock)),
                    asyncio.create_task(guard.idle_loop(clock)),
                    asyncio.create_task(retention_loop(sm, clock, cfg.log_retention_days)),
                    asyncio.create_task(metrics_loop(st)),
                    asyncio.create_task(handoff_loop(st)),
                ]
            log.info("journey_started", llm=services.llm is not None, env=cfg.app_env)
        yield
        for t in tasks:
            t.cancel()
        app.state.journey = None
        if engine is not None:
            await engine.dispose()

    app = FastAPI(title="Journey", version="0.5.0", lifespan=lifespan)
    app.state.journey = None
    errors.install(app)
    app.include_router(rest_router, prefix="/api")
    app.include_router(admin_router, prefix="/api/admin")
    app.include_router(dev_router, prefix="/api/dev")
    app.include_router(ws_router)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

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
