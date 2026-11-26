"""Tool 8 (section 17): open a 'waiting' handoff so staff can join.
The summary is built by code from TripState; the API layer pushes `new_handoff` to admins."""

from app.schemas.tools import EscalateIn
from app.services.handoff import create_handoff
from app.tools.base import ToolContext


async def escalate_to_human(ctx: ToolContext, inp: EscalateIn) -> dict:
    async with ctx.sessionmaker() as db, db.begin():
        h, created = await create_handoff(db, inp.session_id, inp.reason, inp.summary, ctx.clock())
        return {"handoff_id": h.id, "status": h.status, "created": created}
