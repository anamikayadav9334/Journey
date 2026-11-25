"""Shared fixtures. DB tests use TEST_DATABASE_URL (a separate DB whose name contains
'test'); the schema is dropped and re-migrated once per test run. Without it they skip."""

import asyncio
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import BACKEND_DIR, get_settings, normalize_db_url
from app.db import make_engine


def _test_url() -> str:
    s = get_settings()
    url = normalize_db_url(s.test_database_url)
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    db_name = urlsplit(url).path.lstrip("/")
    if "test" not in db_name:
        pytest.exit(f"refusing to wipe database '{db_name}': name must contain 'test'")
    if s.database_url and normalize_db_url(s.database_url) == url:
        pytest.exit("TEST_DATABASE_URL must differ from DATABASE_URL")
    return url


async def _reset_schema(url: str) -> None:
    engine = make_engine(url, null_pool=True)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = _test_url()
    asyncio.run(_reset_schema(url))
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["url"] = url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
async def sessionmaker(test_db_url):
    engine = make_engine(test_db_url, null_pool=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def truncate_all(sm) -> None:
    async with sm() as s, s.begin():
        names = (
            await s.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                    "AND tablename <> 'alembic_version'"
                )
            )
        ).scalars()
        await s.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def clean_db(sessionmaker):
    await truncate_all(sessionmaker)
    return sessionmaker


from tests.support import env  # noqa: E402,F401  (fixture re-export)
