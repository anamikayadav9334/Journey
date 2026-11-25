"""Tool 6: 24 h hold from a valid quote. Atomic inventory update; idempotent per key."""

from app.schemas.tools import CreateBookingHoldIn
from app.services import holds
from app.tools.base import ToolContext


async def create_booking_hold(ctx: ToolContext, inp: CreateBookingHoldIn) -> dict:
    out = await holds.create_hold(
        ctx.sessionmaker,
        session_id=inp.session_id,
        quote_id=inp.quote_id,
        idempotency_key=inp.idempotency_key,
        now=ctx.now(),
        ttl_hours=ctx.hold_ttl_hours,
        turn_id=ctx.turn_id,
    )
    ctx.availability.invalidate_room(out.pop("room_type_id"))
    return out
