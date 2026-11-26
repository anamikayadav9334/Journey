"""Human handoff & takeover (section 17). Pure DB logic; the API layer pushes WS messages.

waiting --take over--> active --hand back--> closed
waiting --2 min, nobody came--> timed_out
Summaries are built from TripState by code (no LLM): what staff need at a glance.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Handoff, Message
from app.models import Session as SessionRow
from app.schemas.trip import TripState
from app.services.audit import add_event
from app.services.catalog import Catalog

OPEN = ("waiting", "active")
WAIT_TIMEOUT_S = 120


class HandoffError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def build_summary(state: TripState, catalog: Catalog | None, reason: str) -> dict[str, Any]:
    """Facts about the trip so far, for staff. Never invented: only what TripState holds."""
    dest = state.destination.area or state.destination.region
    room = prop = None
    if catalog and state.selected.room_type_id in catalog.rooms:
        r = catalog.rooms[state.selected.room_type_id]
        room, prop = r.name, catalog.properties[r.property_id].name
    elif catalog and state.selected.property_id in catalog.properties:
        prop = catalog.properties[state.selected.property_id].name
    return {
        "reason": reason,
        "destination": dest,
        "check_in": state.check_in.isoformat() if state.check_in else None,
        "check_out": state.check_out.isoformat() if state.check_out else None,
        "adults": state.guests.adults,
        "children": state.guests.children,
        "property": prop,
        "room": room,
        "quote_total_paise": state.quote.total_paise if state.quote else None,
        "hold_id": state.hold.hold_id if state.hold else None,
        "stage": state.stage,
    }


def handoff_view(h: Handoff) -> dict[str, Any]:
    return {
        "handoff_id": h.id,
        "session_id": str(h.session_id),
        "status": h.status,
        "reason": h.reason,
        "summary": h.summary,
        "staff_name": h.staff_name,
        "created_at": h.created_at.isoformat() if h.created_at else None,
        "taken_at": h.taken_at.isoformat() if h.taken_at else None,
    }


async def open_handoff(db: AsyncSession, session_id: uuid.UUID) -> Handoff | None:
    return await db.scalar(
        select(Handoff)
        .where(Handoff.session_id == session_id, Handoff.status.in_(OPEN))
        .order_by(Handoff.id.desc())
        .limit(1)
        .with_for_update()
    )


async def create_handoff(
    db: AsyncSession, session_id: uuid.UUID, reason: str, summary: dict, now: datetime
) -> tuple[Handoff, bool]:
    """Open a waiting handoff. Idempotent: an already-open one is returned (created=False)."""
    existing = await open_handoff(db, session_id)
    if existing:
        return existing, False
    h = Handoff(
        session_id=session_id, reason=reason, summary=summary, status="waiting", created_at=now
    )
    db.add(h)
    await db.flush()
    add_event(
        db,
        type="handoff_created",
        actor="bot",
        session_id=session_id,
        data={"handoff_id": h.id, "reason": reason},
    )
    return h, True


class HandoffService:
    def __init__(self, sm: async_sessionmaker[AsyncSession], clock, staff_name: str):
        self.sm, self.clock, self.staff_name = sm, clock, staff_name

    async def _session(self, db: AsyncSession, sid: uuid.UUID) -> SessionRow:
        sess = await db.get(SessionRow, sid, with_for_update=True)
        if sess is None:
            raise HandoffError("NOT_FOUND", "Chat session not found.")
        return sess

    def _system(self, db: AsyncSession, sid: uuid.UUID, text: str) -> None:
        db.add(Message(session_id=sid, role="system", text=text, payload={}))

    async def takeover(self, sid: uuid.UUID) -> dict[str, Any]:
        """Staff joins. Works on a waiting handoff, or proactively on any live chat."""
        now = self.clock()
        async with self.sm() as db, db.begin():
            sess = await self._session(db, sid)
            if sess.status != "active":
                raise HandoffError("VALIDATION", "This chat has ended.")
            h = await open_handoff(db, sid)
            if h and h.status == "active":
                raise HandoffError("VALIDATION", f"{h.staff_name} is already in this chat.")
            if h is None:
                h = Handoff(
                    session_id=sid,
                    reason="staff_initiated",
                    summary={"reason": "staff_initiated"},
                    status="waiting",
                    created_at=now,
                )
                db.add(h)
            h.status, h.staff_name, h.taken_at = "active", self.staff_name, now
            sess.mode = "human"
            sess.last_active_at = now
            self._system(db, sid, f"{self.staff_name} joined the chat.")
            await db.flush()
            add_event(
                db,
                type="handoff_taken",
                actor="staff",
                session_id=sid,
                data={"handoff_id": h.id, "staff_name": self.staff_name},
            )
            return handoff_view(h)

    async def staff_message(self, sid: uuid.UUID, text: str) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise HandoffError("VALIDATION", "Message is empty.")
        if len(text) > 1000:
            raise HandoffError("VALIDATION", "Message is too long (max 1000 characters).")
        async with self.sm() as db, db.begin():
            sess = await self._session(db, sid)
            if sess.mode != "human":
                raise HandoffError("VALIDATION", "Take over the chat before sending messages.")
            sess.last_active_at = self.clock()
            db.add(
                Message(
                    session_id=sid,
                    role="staff",
                    text=text,
                    payload={"staff_name": self.staff_name},
                )
            )
            add_event(
                db,
                type="staff_message",
                actor="staff",
                session_id=sid,
                data={"chars": len(text), "text": text},
            )
        return {"text": text, "name": self.staff_name}

    async def handback(self, sid: uuid.UUID) -> dict[str, Any]:
        now = self.clock()
        async with self.sm() as db, db.begin():
            sess = await self._session(db, sid)
            if sess.mode != "human":
                raise HandoffError("VALIDATION", "The AI is already handling this chat.")
            h = await open_handoff(db, sid)
            if h:
                h.status, h.closed_at = "closed", now
            sess.mode = "ai"
            sess.last_active_at = now
            self._system(db, sid, "Journey is back to help you.")
            add_event(
                db,
                type="handoff_closed",
                actor="staff",
                session_id=sid,
                data={"handoff_id": h.id if h else None},
            )
            return {"handoff_id": h.id if h else None, "status": "closed"}

    async def expire_waiting(self, timeout_s: int = WAIT_TIMEOUT_S) -> list[dict[str, Any]]:
        """Waiting too long with no staff -> timed_out; the guest is told we'll call."""
        now = self.clock()
        cutoff = now - timedelta(seconds=timeout_s)
        out = []
        async with self.sm() as db, db.begin():
            rows = (
                await db.scalars(
                    select(Handoff)
                    .where(Handoff.status == "waiting", Handoff.created_at <= cutoff)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for h in rows:
                sess = await db.get(SessionRow, h.session_id)
                text = f"Our team will call you at {sess.guest_phone_masked}."
                h.status, h.closed_at = "timed_out", now
                db.add(
                    Message(
                        session_id=h.session_id,
                        role="assistant",
                        text=text,
                        payload={"route": "handoff_timeout", "chips": [], "cards": []},
                    )
                )
                add_event(
                    db,
                    type="handoff_timed_out",
                    actor="system",
                    session_id=h.session_id,
                    data={"handoff_id": h.id},
                )
                out.append({"session_id": h.session_id, "handoff_id": h.id, "text": text})
        return out

    async def queue(self) -> list[dict[str, Any]]:
        async with self.sm() as db:
            rows = (
                await db.scalars(
                    select(Handoff).where(Handoff.status.in_(OPEN)).order_by(Handoff.created_at)
                )
            ).all()
        return [handoff_view(h) for h in rows]
