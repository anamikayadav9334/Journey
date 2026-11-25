"""Phase 1 'done when': migrate, seed twice (idempotent), inventory today->+180, planted cases."""

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.dates import next_weekend, nights, today_ist
from app.models import (
    Ad,
    Addon,
    Event,
    Faq,
    Inventory,
    MinStayRule,
    Policy,
    Property,
    RateRule,
    RoomType,
)
from app.services.inventory import HORIZON_DAYS, refresh_inventory
from seed.seed import run_seed

TODAY = today_ist()  # the suite seeds once, relative to today (fixed-date cases: unit tests)
COUNTED = [Property, RoomType, RateRule, MinStayRule, Inventory, Policy, Addon, Ad, Faq]


async def _counts(sm) -> dict[str, int]:
    async with sm() as s:
        return {
            m.__tablename__: await s.scalar(select(func.count()).select_from(m)) for m in COUNTED
        }


async def _free(sm, prop: str, room: str, day: date) -> int:
    async with sm() as s:
        return await s.scalar(
            select(Inventory.units_total - Inventory.units_held - Inventory.units_booked)
            .join(RoomType, RoomType.id == Inventory.room_type_id)
            .join(Property, Property.id == RoomType.property_id)
            .where(Property.slug == prop, RoomType.slug == room, Inventory.date == day)
        )


@pytest.fixture
async def seeded(clean_db):
    return clean_db


async def test_migration_creates_all_tables(sessionmaker):
    async with sessionmaker() as s:
        n = await s.scalar(
            text(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name <> 'alembic_version'"
            )
        )
    assert n == 20


async def test_seed_is_idempotent(seeded):
    first = await _counts(seeded)
    await run_seed(seeded, today=TODAY)
    assert await _counts(seeded) == first
    assert first["properties"] == 6
    assert first["room_types"] == 17
    assert first["policies"] == 12
    assert first["addons"] == 18
    assert first["ads"] == 9
    assert first["faqs"] == 9
    assert first["inventory"] == 17 * (HORIZON_DAYS + 1)


async def test_inventory_spans_today_to_180_days(seeded):
    async with seeded() as s:
        rows = (
            await s.execute(
                select(
                    Inventory.room_type_id,
                    func.min(Inventory.date),
                    func.max(Inventory.date),
                    func.count(),
                ).group_by(Inventory.room_type_id)
            )
        ).all()
    assert len(rows) == 17
    for _, lo, hi, n in rows:
        assert (lo, hi, n) == (TODAY, TODAY + timedelta(days=HORIZON_DAYS), HORIZON_DAYS + 1)


async def test_family_pool_villa_sold_out_next_weekend(seeded):
    fri, sun = next_weekend(TODAY)
    for d in nights(fri, sun):
        assert await _free(seeded, "casa-azul-villas", "family-pool-villa", d) == 0
    # neighbours untouched; other rooms that weekend untouched
    assert await _free(seeded, "casa-azul-villas", "family-pool-villa", fri - timedelta(1)) == 1
    assert await _free(seeded, "casa-azul-villas", "family-pool-villa", sun) == 1
    assert await _free(seeded, "casa-azul-villas", "private-pool-villa", fri) == 2


async def test_money_is_integer_paise(seeded):
    async with seeded() as s:
        rate = await s.scalar(
            select(RoomType.base_rate_paise).where(RoomType.slug == "private-pool-villa")
        )
        prices = (await s.scalars(select(Addon.price_paise))).all()
        ad = await s.scalar(select(Ad.price_text).where(Ad.slug == "similar-north-goa"))
    assert rate == 1_850_000 and isinstance(rate, int)
    assert all(isinstance(p, int) and p % 100 == 0 for p in prices)
    assert ad == "From ₹6,500 per night"  # derived from Palm Shade's lowest base rate


async def test_inventory_check_prevents_overbooking(seeded):
    async with seeded() as s:
        with pytest.raises(IntegrityError):
            await s.execute(
                text("UPDATE inventory SET units_booked = units_total + 1 WHERE date = :d"),
                {"d": TODAY},
            )
        await s.rollback()


async def test_events_are_append_only(clean_db):
    sessionmaker = clean_db
    async with sessionmaker() as s, s.begin():
        s.add(Event(actor="system", type="error", data={"x": 1}))
    async with sessionmaker() as s:
        with pytest.raises(DBAPIError, match="append-only"):
            await s.execute(text("UPDATE events SET type = 'tampered'"))
        await s.rollback()
    async with sessionmaker() as s, s.begin():  # retention deletes are allowed
        await s.execute(text("DELETE FROM events WHERE type = 'error'"))


async def test_refresh_extends_window_and_keeps_bookings(seeded):
    tomorrow = TODAY + timedelta(days=1)
    async with seeded() as s, s.begin():
        await refresh_inventory(s, tomorrow)
    async with seeded() as s:
        hi = await s.scalar(select(func.max(Inventory.date)))
    assert hi == tomorrow + timedelta(days=HORIZON_DAYS)
    fri, _ = next_weekend(TODAY)
    assert await _free(seeded, "casa-azul-villas", "family-pool-villa", fri) == 0
    async with seeded() as s, s.begin():  # undo the extra day so later counts hold
        await s.execute(
            text("DELETE FROM inventory WHERE date > :d"),
            {"d": TODAY + timedelta(days=HORIZON_DAYS)},
        )


async def test_health_db_ok(test_db_url, monkeypatch):
    from app import config, db

    monkeypatch.setenv("DATABASE_URL", test_db_url)
    config.get_settings.cache_clear()
    try:
        assert await db.check_db() == "ok"
    finally:
        await db.dispose_engine()
        config.get_settings.cache_clear()


async def test_idle_in_transaction_timeout_is_set(sessionmaker):
    async with sessionmaker() as s:
        value = await s.scalar(text("SHOW idle_in_transaction_session_timeout"))
    assert value == "15s"
