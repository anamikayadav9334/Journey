"""Append-only event writer (section 9). Phase 5 adds PII masking + traces on top."""

import json
import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Event
from app.observability.pii import mask

log = structlog.get_logger()


def add_event(
    session: AsyncSession,
    *,
    type: str,
    actor: str = "system",
    session_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
    latency_ms: int | None = None,
    **extra: Any,
) -> None:
    """Add an event to the caller's transaction (commits with the business change).
    Data is made JSON-safe and phone numbers are masked before it is stored."""
    safe = mask(json.loads(json.dumps(data, default=str))) if data is not None else None
    session.add(
        Event(
            type=type,
            actor=actor,
            session_id=session_id,
            turn_id=turn_id,
            data=safe,
            latency_ms=latency_ms,
            **extra,
        )
    )


async def record_event(sessionmaker: async_sessionmaker[AsyncSession], **kw: Any) -> None:
    """Write an event in its own transaction. Never raises (logging must not break a turn)."""
    try:
        async with sessionmaker() as s, s.begin():
            add_event(s, **kw)
    except Exception as exc:
        log.error("event_write_failed", type=kw.get("type"), error=str(exc))
