"""Tool context + failure type shared by all tools."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.dates import today_ist
from app.schemas.tools import ToolErrorCode
from app.services.availability_cache import AvailabilityCache
from app.services.catalog import CatalogService


class ToolFailure(Exception):
    def __init__(self, code: ToolErrorCode, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ToolContext:
    sessionmaker: async_sessionmaker[AsyncSession]
    catalog: CatalogService
    availability: AvailabilityCache
    session_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    tax_rate_pct: int = 12
    quote_ttl_min: int = 30
    hold_ttl_hours: int = 24
    timeout_s: float = 3.0
    # If set, tool_call events are appended here and written with the turn (one transaction).
    pending_events: list[dict] | None = None
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self.clock()

    def today(self) -> date:
        return today_ist(self.now())
