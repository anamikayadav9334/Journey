"""Async SQLAlchemy engine + session factory (lazy, so the app boots without a DB)."""

import asyncio
from collections.abc import AsyncIterator
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import get_settings, normalize_db_url

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def asyncpg_connect_args(url: str) -> dict:
    if "-pooler" in (urlsplit(url).hostname or ""):
        # Neon's pooled endpoint is PgBouncer: no asyncpg statement cache, unique
        # prepared-statement names so pooled server connections never collide.
        return {
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__",
        }
    return {}


def make_engine(url: str, *, null_pool: bool = False, pool_size: int = 5) -> AsyncEngine:
    url = normalize_db_url(url)
    connect_args = asyncpg_connect_args(url)
    # Direct endpoint (recommended here: one worker, small pool) keeps the statement
    # cache -> one round trip per repeated query. pre_ping survives Neon auto-suspend.
    kwargs: dict = {"connect_args": connect_args, "pool_pre_ping": True}
    if null_pool:
        kwargs["poolclass"] = NullPool
    else:
        kwargs.update(pool_size=pool_size, max_overflow=5)
    return create_async_engine(url, **kwargs)


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        url = get_settings().database_url
        if not url:
            raise RuntimeError("DATABASE_URL is not set (see backend/.env.example)")
        _engine = make_engine(url)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


async def check_db(timeout_s: float = 10.0) -> str:
    """'ok' | 'error' | 'not_configured' — used by /api/health."""
    if not get_settings().database_url:
        return "not_configured"
    try:
        async with asyncio.timeout(timeout_s):
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        return "ok"
    except Exception:
        return "error"


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
