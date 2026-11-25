"""Shared fixtures. DB tests use TEST_DATABASE_URL (a separate DB whose name contains
'test'). Once per run: drop + re-migrate the schema and seed (dates relative to today).
Before each DB test: a cheap reset of the mutable tables only (fast on a remote DB)."""

import asyncio
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import BACKEND_DIR, get_settings, normalize_db_url
from app.core.dates import today_ist
from app.db import make_engine
from app.services.inventory import apply_planted_sold_out

ACTIVITY_TABLES = [
    "sessions", "messages", "trip_states", "images", "quotes", "holds", "payments",
    "bookings", "handoffs", "events", "llm_usage_daily",
]  # fmt: skip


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


@pytest.fixture(scope="session")
async def sessionmaker(test_db_url):
    """One pooled engine for the whole run (connections are slow to open on Neon)."""
    engine = make_engine(test_db_url, pool_size=8)  # + overflow: room for parallel holds
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(scope="session")
async def seeded_db(sessionmaker):
    from seed.seed import run_seed

    await run_seed(sessionmaker, today=today_ist())
    return sessionmaker


async def reset_mutable(sm) -> None:
    """Back to 'freshly seeded': no activity, no held/booked units (planted re-applied)."""
    async with sm() as s, s.begin():
        await s.execute(text(f"TRUNCATE {', '.join(ACTIVITY_TABLES)} RESTART IDENTITY CASCADE"))
        await s.execute(
            text(
                "UPDATE inventory SET units_held = 0, units_booked = 0 "
                "WHERE units_held > 0 OR units_booked > 0"
            )
        )
        await apply_planted_sold_out(s, today_ist())


@pytest.fixture
async def clean_db(seeded_db):
    await reset_mutable(seeded_db)
    return seeded_db


from tests.support import catalog_service, env  # noqa: E402,F401  (fixture re-export)
