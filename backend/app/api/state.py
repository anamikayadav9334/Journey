"""Per-process app state (single worker, D4) + the WebSocket connection registry."""

import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog
from fastapi import Request, WebSocket

from app.core.pipeline import Pipeline
from app.services.handoff import HandoffService
from app.services.runtime import Services
from app.services.sessions import SessionGuard

log = structlog.get_logger()


class Registry:
    """Open sockets: guests per session, and admins."""

    def __init__(self) -> None:
        self.guests: dict[uuid.UUID, set[WebSocket]] = {}
        self.admins: set[WebSocket] = set()

    def add_guest(self, sid: uuid.UUID, ws: WebSocket) -> None:
        self.guests.setdefault(sid, set()).add(ws)

    def remove_guest(self, sid: uuid.UUID, ws: WebSocket) -> None:
        self.guests.get(sid, set()).discard(ws)

    async def to_session(self, sid: uuid.UUID, msg: dict[str, Any]) -> None:
        for ws in list(self.guests.get(sid, ())):
            try:
                await ws.send_json(msg)
            except Exception:
                self.remove_guest(sid, ws)

    async def to_admins(self, msg: dict[str, Any]) -> None:
        for ws in list(self.admins):
            try:
                await ws.send_json(msg)
            except Exception:
                self.admins.discard(ws)


@dataclass
class AppState:
    services: Services
    pipeline: Pipeline
    guard: SessionGuard
    registry: Registry = field(default_factory=Registry)
    handoffs: HandoffService = field(init=False)

    def __post_init__(self) -> None:
        s = self.services
        self.handoffs = HandoffService(s.sm, s.clock, s.settings.staff_name)


def get_state(request: Request) -> AppState:
    st = getattr(request.app.state, "journey", None)
    if st is None:
        from app.api.errors import ApiError

        raise ApiError("INTERNAL", "Database is not configured.")
    return st
