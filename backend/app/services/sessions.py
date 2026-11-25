"""Demo sessions + abuse limits (sections 19, D11, D14). In-memory windows: single worker (D4).

- Active-session cap (SESSION_CAP=5). A session is active until idle for 15 min.
- Per IP: 3 new sessions / hour (raw IPs are never stored: HMAC hash only).
- Per session: 20 messages / 10 min, 60 / day. Message length <= 1,000 chars.
"""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.errors import ApiError
from app.models import Session
from app.observability.pii import mask_text
from app.services.audit import add_event

log = structlog.get_logger()

DEMO_GUEST_NAME = "Demo Guest"
DEMO_GUEST_PHONE = "+91 90000 00001"
MAX_MESSAGE_CHARS = 1000
IP_SESSIONS_PER_HOUR = 3
MSG_PER_10_MIN = 20
MSG_PER_DAY = 60
IDLE_CHECK_EVERY_S = 60


def ip_hash(ip: str, secret: bytes) -> str:
    return hmac.new(secret, ip.encode(), hashlib.sha256).hexdigest()[:32]


class Window:
    """Sliding-window counter: allow() records a hit if under the limit."""

    def __init__(self, limit: int, period: timedelta):
        self.limit, self.period = limit, period
        self._hits: dict[str, deque[datetime]] = defaultdict(deque)

    def allow(self, key: str, now: datetime) -> bool:
        q = self._hits[key]
        while q and now - q[0] >= self.period:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


class SessionGuard:
    def __init__(
        self, sm: async_sessionmaker[AsyncSession], *, cap: int, idle_min: int, secret: str = ""
    ):
        self.sm = sm
        self.cap = cap
        self.idle = timedelta(minutes=idle_min)
        self._secret = secret.encode() if secret else secrets.token_bytes(32)
        self._ip = Window(IP_SESSIONS_PER_HOUR, timedelta(hours=1))
        self._msg_short = Window(MSG_PER_10_MIN, timedelta(minutes=10))
        self._msg_day = Window(MSG_PER_DAY, timedelta(days=1))
        self._create_lock = asyncio.Lock()

    async def close_idle(self, now: datetime) -> int:
        async with self.sm() as s, s.begin():
            res = await s.execute(
                update(Session)
                .where(Session.status == "active", Session.last_active_at < now - self.idle)
                .values(status="closed")
            )
            return res.rowcount or 0

    async def active_count(self, now: datetime) -> int:
        async with self.sm() as s:
            return await s.scalar(
                select(func.count())
                .select_from(Session)
                .where(Session.status == "active", Session.last_active_at >= now - self.idle)
            )

    async def create(self, *, ip: str, user_agent: str | None, now: datetime) -> Session:
        hashed = ip_hash(ip or "unknown", self._secret)
        async with self._create_lock:  # cap check + insert can't interleave
            await self.close_idle(now)
            if await self.active_count(now) >= self.cap:
                raise ApiError(
                    "DEMO_FULL", "The demo is full right now. Please try in a few minutes."
                )
            if not self._ip.allow(hashed, now):
                raise ApiError("RATE_LIMITED", "Too many new chats from your network. Try later.")
            async with self.sm() as s, s.begin():
                row = Session(
                    id=uuid.uuid4(),
                    guest_name=DEMO_GUEST_NAME,
                    guest_phone_masked=mask_text(DEMO_GUEST_PHONE),
                    ip_hash=hashed,
                    user_agent=(user_agent or "")[:300],
                    created_at=now,
                    last_active_at=now,
                )
                s.add(row)
                add_event(
                    s,
                    type="session_created",
                    session_id=row.id,
                    data={"user_agent": row.user_agent[:80]},
                )
            return row

    async def ensure_active(self, session_id: uuid.UUID, now: datetime) -> Session:
        """Load the session; a chat closed for idleness is reopened if there is room."""
        async with self.sm() as s, s.begin():
            row = await s.get(Session, session_id, with_for_update=True)
            if row is None:
                raise ApiError("NOT_FOUND", "Chat session not found.")
            if row.status == "closed":
                async with self._create_lock:
                    if await self.active_count(now) >= self.cap:
                        raise ApiError("DEMO_FULL", "The demo is full right now. Please try later.")
                row.status = "active"
            row.last_active_at = now
            return row

    def check_message(self, session_id: uuid.UUID, text: str | None, now: datetime) -> None:
        if text is not None and len(text) > MAX_MESSAGE_CHARS:
            raise ApiError("VALIDATION", f"Messages can be up to {MAX_MESSAGE_CHARS} characters.")
        key = str(session_id)
        if not self._msg_day.allow(key, now):
            raise ApiError("RATE_LIMITED", "Daily message limit reached for this demo chat.")
        if not self._msg_short.allow(key, now):
            raise ApiError("RATE_LIMITED", "You're sending messages quickly. Please wait a minute.")

    async def idle_loop(self, clock) -> None:
        while True:
            try:
                n = await self.close_idle(clock())
                if n:
                    log.info("sessions_closed_idle", count=n)
            except Exception as exc:
                log.error("idle_close_failed", error=str(exc))
            await asyncio.sleep(IDLE_CHECK_EVERY_S)
