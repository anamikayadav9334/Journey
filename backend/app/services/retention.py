"""Daily retention job (section 21): the ONLY deletion the app performs.
Events and messages older than LOG_RETENTION_DAYS are removed."""

import asyncio
from datetime import datetime, timedelta

import structlog
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Event, Message

log = structlog.get_logger()
EVERY_S = 24 * 3600


async def purge_old(sm: async_sessionmaker[AsyncSession], now: datetime, days: int) -> dict:
    cutoff = now - timedelta(days=days)
    async with sm() as s, s.begin():
        ev = await s.execute(delete(Event).where(Event.ts < cutoff))
        msg = await s.execute(delete(Message).where(Message.created_at < cutoff))
    return {"events": ev.rowcount or 0, "messages": msg.rowcount or 0}


async def retention_loop(sm, clock, days: int) -> None:
    while True:
        try:
            out = await purge_old(sm, clock(), days)
            log.info("retention_purge", **out)
        except Exception as exc:
            log.error("retention_failed", error=str(exc))
        await asyncio.sleep(EVERY_S)
