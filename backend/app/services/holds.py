"""Holds, expiry and demo payment (section 11.4). All inventory changes are atomic.

Locking: nights are always updated in ascending date order, so concurrent holds on
the same room queue on the same rows and can't deadlock. Postgres re-checks the
WHERE clause after a blocked UPDATE, so the loser sees 0 rows -> SOLD_OUT.
"""

import asyncio
import secrets
import uuid
from datetime import datetime, timedelta

import structlog
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.dates import nights
from app.models import Booking, Hold, Payment, Quote
from app.services.audit import add_event
from app.tools.base import ToolFailure

log = structlog.get_logger()
REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
EXPIRY_EVERY_S = 60

TAKE = text(
    """
    UPDATE inventory SET units_held = units_held + :u
    WHERE room_type_id = :r AND date = :d AND units_total - units_held - units_booked >= :u
    """
)
RELEASE = text(
    """
    UPDATE inventory SET units_held = units_held - :u
    WHERE room_type_id = :r AND date >= :ci AND date < :co
    """
)
CONFIRM = text(
    """
    UPDATE inventory SET units_held = units_held - :u, units_booked = units_booked + :u
    WHERE room_type_id = :r AND date >= :ci AND date < :co
    """
)


def _units(quote: Quote) -> int:
    return int((quote.breakdown or {}).get("units", 1))


def _hold_out(h: Hold, reused: bool) -> dict:
    return {
        "hold_id": str(h.id),
        "status": h.status,
        "expires_at": h.expires_at.isoformat(),
        "room_type_id": h.room_type_id,
        "quote_id": str(h.quote_id),
        "reused": reused,
    }


async def _existing(s: AsyncSession, session_id, key: str, quote_id) -> Hold | None:
    h = await s.scalar(select(Hold).where(Hold.idempotency_key == key))
    if h is None:  # same quote already held under another key (double click) -> same hold
        h = await s.scalar(
            select(Hold).where(Hold.quote_id == quote_id, Hold.status.in_(["active", "paid"]))
        )
    if h is not None and h.session_id != session_id:
        raise ToolFailure("VALIDATION", "idempotency key belongs to another session")
    return h


async def create_hold(
    sm: async_sessionmaker[AsyncSession],
    *,
    session_id: uuid.UUID,
    quote_id: uuid.UUID,
    idempotency_key: str,
    now: datetime,
    ttl_hours: int,
    turn_id: uuid.UUID | None = None,
) -> dict:
    async with sm() as s:
        h = await _existing(s, session_id, idempotency_key, quote_id)
        if h:
            return _hold_out(h, reused=True)
    try:
        async with sm() as s, s.begin():
            quote = await s.get(Quote, quote_id)
            if quote is None or quote.session_id != session_id:
                raise ToolFailure("NOT_FOUND", "quote not found for this session")
            if quote.valid_until <= now:
                raise ToolFailure("VALIDATION", "quote expired; please re-price")
            u = _units(quote)
            for d in nights(quote.check_in, quote.check_out):
                res = await s.execute(TAKE, {"u": u, "r": quote.room_type_id, "d": d})
                if res.rowcount != 1:
                    raise ToolFailure("SOLD_OUT", f"no unit left on {d.isoformat()}")
            hold = Hold(
                session_id=session_id,
                quote_id=quote.id,
                room_type_id=quote.room_type_id,
                check_in=quote.check_in,
                check_out=quote.check_out,
                status="active",
                idempotency_key=idempotency_key,
                expires_at=now + timedelta(hours=ttl_hours),
            )
            s.add(hold)
            await s.flush()
            add_event(
                s,
                type="hold_created",
                actor="bot",
                session_id=session_id,
                turn_id=turn_id,
                data={
                    "hold_id": str(hold.id),
                    "quote_id": str(quote.id),
                    "units": u,
                    "room_type_id": quote.room_type_id,
                },  # fmt: skip
            )
            return _hold_out(hold, reused=False)
    except IntegrityError:
        # Same idempotency key raced us and won: return that hold.
        async with sm() as s:
            h = await _existing(s, session_id, idempotency_key, quote_id)
            if h:
                return _hold_out(h, reused=True)
        raise


async def expire_holds(sm: async_sessionmaker[AsyncSession], now: datetime) -> list[dict]:
    """Release every active hold past expires_at. Returns [{hold_id, room_type_id}]."""
    expired = []
    async with sm() as s, s.begin():
        rows = (
            await s.execute(
                select(Hold, Quote)
                .join(Quote, Quote.id == Hold.quote_id)
                .where(Hold.status == "active", Hold.expires_at <= now)
                .order_by(Hold.room_type_id, Hold.check_in)
                .with_for_update(of=Hold, skip_locked=True)
            )
        ).all()
        for hold, quote in rows:
            await s.execute(
                RELEASE,
                {
                    "u": _units(quote),
                    "r": hold.room_type_id,
                    "ci": hold.check_in,
                    "co": hold.check_out,
                },  # fmt: skip
            )
            hold.status = "expired"
            add_event(
                s,
                type="hold_expired",
                session_id=hold.session_id,
                data={"hold_id": str(hold.id), "room_type_id": hold.room_type_id},
            )
            expired.append({"hold_id": str(hold.id), "room_type_id": hold.room_type_id})
    return expired


def new_reference() -> str:
    return "JRN-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(6))


async def pay_hold(
    sm: async_sessionmaker[AsyncSession],
    *,
    hold_id: uuid.UUID,
    outcome: str,
    now: datetime,
) -> dict:
    """Demo payment. success -> booked + JRN reference; failed -> hold stays active (D12)."""
    if outcome not in ("success", "failed"):
        raise ToolFailure("VALIDATION", "outcome must be success or failed")
    async with sm() as s, s.begin():
        hold = await s.get(Hold, hold_id, with_for_update=True)
        if hold is None:
            raise ToolFailure("NOT_FOUND", "hold not found")
        if hold.status == "paid":
            ref = await s.scalar(select(Booking.reference).where(Booking.hold_id == hold.id))
            return {"hold_id": str(hold.id), "status": "paid", "reference": ref, "reused": True,
                    "room_type_id": hold.room_type_id}  # fmt: skip
        if hold.status != "active" or hold.expires_at <= now:
            raise ToolFailure("VALIDATION", "hold is no longer active")
        quote = await s.get(Quote, hold.quote_id)
        s.add(Payment(hold_id=hold.id, outcome=outcome, amount_paise=quote.total_paise))
        add_event(
            s,
            type="payment",
            actor="guest",
            session_id=hold.session_id,
            data={"hold_id": str(hold.id), "outcome": outcome, "amount_paise": quote.total_paise},
        )
        if outcome == "failed":
            return {
                "hold_id": str(hold.id),
                "status": "active",
                "outcome": "failed",
                "expires_at": hold.expires_at.isoformat(),
                "room_type_id": hold.room_type_id,
            }
        res = await s.execute(
            CONFIRM,
            {
                "u": _units(quote),
                "r": hold.room_type_id,
                "ci": hold.check_in,
                "co": hold.check_out,
            },  # fmt: skip
        )
        if res.rowcount != len(nights(hold.check_in, hold.check_out)):
            raise ToolFailure("INTERNAL", "inventory rows missing for this hold")
        hold.status = "paid"
        for _ in range(5):
            ref = new_reference()
            exists = await s.scalar(select(Booking.id).where(Booking.reference == ref))
            if not exists:
                break
        s.add(Booking(hold_id=hold.id, reference=ref))
        add_event(
            s,
            type="booking",
            session_id=hold.session_id,
            data={"hold_id": str(hold.id), "reference": ref},
        )
        return {"hold_id": str(hold.id), "status": "paid", "outcome": "success",
                "reference": ref, "reused": False, "room_type_id": hold.room_type_id}  # fmt: skip


async def expiry_loop(sm: async_sessionmaker[AsyncSession], availability, clock) -> None:
    """Background task (single worker): expire holds every 60 s. Never crashes the app."""
    while True:
        try:
            for h in await expire_holds(sm, clock()):
                availability.invalidate_room(h["room_type_id"])
                log.info("hold_expired", **h)
        except Exception as exc:
            log.error("hold_expiry_failed", error=str(exc))
        await asyncio.sleep(EXPIRY_EVERY_S)
