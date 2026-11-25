"""Shared test helpers: a freshly seeded DB (dates relative to real today) + tool context."""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta

import pytest

from app.core.dates import next_weekend, today_ist
from app.models import Session
from app.services.availability_cache import AvailabilityCache
from app.services.catalog import CatalogService
from app.tools.base import ToolContext

SEASONS = [((12, 15), (3, 1))]  # union of seeded seasons (Dec 15 .. Feb 28), with margin


def in_season(d: date) -> bool:
    (sm, sd), (em, ed) = SEASONS[0]
    return (d.month, d.day) >= (sm, sd) or (d.month, d.day) < (em, ed)


def plain_midweek(today: date) -> tuple[date, date]:
    """A Tue->Thu stay with no weekend/season uplift, within the inventory window."""
    d = today + timedelta(days=7)
    while d.weekday() != 1 or in_season(d) or in_season(d + timedelta(days=2)):
        d += timedelta(days=1)
    return d, d + timedelta(days=2)


def plain_weekend(today: date) -> tuple[date, date]:
    """A Fri->Sun stay outside season, after next weekend (so not the planted sold-out)."""
    fri, _ = next_weekend(today)
    fri += timedelta(days=7)
    while in_season(fri) or in_season(fri + timedelta(days=2)):
        fri += timedelta(days=7)
    return fri, fri + timedelta(days=2)


@dataclass
class Env:
    ctx: ToolContext
    sm: object
    session_id: uuid.UUID
    today: date
    rooms: dict[str, int]  # "property/room" -> id
    props: dict[str, int]

    def room(self, key: str) -> int:
        return self.rooms[key]

    async def new_session(self) -> uuid.UUID:
        async with self.sm() as s, s.begin():
            row = Session(guest_name="Demo Guest", guest_phone_masked="+91 900XXXXX01")
            s.add(row)
            await s.flush()
            return row.id

    def ctx_for(self, session_id: uuid.UUID, **kw) -> ToolContext:
        fields = {**self.ctx.__dict__, "session_id": session_id, **kw}
        return ToolContext(**fields)


@pytest.fixture(scope="session")
async def catalog_service(seeded_db) -> CatalogService:
    """Catalog is seeded once per run, so one loaded cache serves every test."""
    svc = CatalogService(seeded_db)
    await svc.get()
    return svc


@pytest.fixture
async def env(clean_db, catalog_service) -> Env:
    today = today_ist()
    catalog = catalog_service
    cat = await catalog.get()
    rooms = {f"{cat.properties[r.property_id].slug}/{r.slug}": r.id for r in cat.rooms.values()}
    props = {p.slug: p.id for p in cat.properties.values()}
    # Generous budget: DB tests check correctness, not network latency to a remote DB.
    # The 3 s production budget is tested with a deliberately slow fake tool.
    ctx = ToolContext(
        sessionmaker=clean_db, catalog=catalog, availability=AvailabilityCache(), timeout_s=60
    )
    e = Env(ctx=ctx, sm=clean_db, session_id=uuid.uuid4(), today=today, rooms=rooms, props=props)
    e.session_id = await e.new_session()
    e.ctx = e.ctx_for(e.session_id)
    return e
