"""Inventory window + planted edge cases (owner-approved, keeps the demo from going stale).

- Ensures every room has an inventory row for each date today..today+HORIZON (IST).
- Re-applies planted sold-out dates from seed/data/overrides.json.
Run by seed.py and by a daily background task in app.main.
"""

import asyncio
import json
from datetime import date, datetime, timedelta

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import BACKEND_DIR
from app.core.dates import IST, next_weekend, nights, this_weekend, today_ist

HORIZON_DAYS = 180
OVERRIDES_FILE = BACKEND_DIR / "seed" / "data" / "overrides.json"
log = structlog.get_logger()


def planted_nights(when: str, today: date) -> list[date]:
    resolvers = {"this_weekend": this_weekend, "next_weekend": next_weekend}
    if when not in resolvers:
        raise ValueError(f"unknown override window: {when}")
    return nights(*resolvers[when](today))


async def extend_inventory(session: AsyncSession, today: date) -> int:
    """Insert missing rows; sync units_total when it can be lowered safely. Returns rowcount."""
    result = await session.execute(
        text(
            """
            INSERT INTO inventory (room_type_id, date, units_total)
            SELECT r.id, d::date, r.units_total
            FROM room_types r
            CROSS JOIN generate_series(CAST(:start AS date), CAST(:end AS date), interval '1 day') d
            ON CONFLICT (room_type_id, date) DO UPDATE
              SET units_total = EXCLUDED.units_total
              WHERE inventory.units_total <> EXCLUDED.units_total
                AND inventory.units_held + inventory.units_booked <= EXCLUDED.units_total
            """
        ),
        {"start": today, "end": today + timedelta(days=HORIZON_DAYS)},
    )
    return result.rowcount or 0


async def apply_planted_sold_out(session: AsyncSession, today: date) -> list[dict]:
    overrides = json.loads(OVERRIDES_FILE.read_text())
    applied = []
    for o in overrides.get("sold_out", []):
        dates = planted_nights(o["when"], today)
        await session.execute(
            text(
                """
                UPDATE inventory i SET units_booked = i.units_total - i.units_held
                FROM room_types r JOIN properties p ON p.id = r.property_id
                WHERE i.room_type_id = r.id AND p.slug = :prop AND r.slug = :room
                  AND i.date = ANY(:dates)
                """
            ),
            {"prop": o["property"], "room": o["room"], "dates": dates},
        )
        applied.append({**o, "dates": [d.isoformat() for d in dates]})
    return applied


async def refresh_inventory(session: AsyncSession, today: date | None = None) -> dict:
    today = today or today_ist()
    rows = await extend_inventory(session, today)
    planted = await apply_planted_sold_out(session, today)
    return {"today": today.isoformat(), "rows_upserted": rows, "planted": planted}


async def daily_refresh_loop(sessionmaker) -> None:
    """Refresh now, then shortly after every IST midnight. Never crashes the app."""
    while True:
        try:
            async with sessionmaker() as session, session.begin():
                info = await refresh_inventory(session)
            log.info("inventory_refreshed", **info)
        except Exception as exc:  # DB down etc. — retry next cycle
            log.error("inventory_refresh_failed", error=str(exc))
        now = datetime.now(IST)
        next_run = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), IST)
        await asyncio.sleep((next_run - now).total_seconds() + 300)
