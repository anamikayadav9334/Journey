"""Daily token budget (section 19). The day follows Gemini's quota reset: midnight
US Pacific (~1:30 pm IST). At >= 80% of DAILY_TOKEN_BUDGET -> degraded mode."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import LlmUsageDaily

PACIFIC = ZoneInfo("America/Los_Angeles")
DEGRADED_AT = 0.8


def quota_day(now: datetime) -> date:
    return now.astimezone(PACIFIC).date()


class DailyBudget:
    def __init__(
        self,
        sm: async_sessionmaker[AsyncSession] | None,
        limit_tokens: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._sm = sm
        self.limit = limit_tokens
        self._clock = clock
        self._day: date | None = None
        self._used = 0

    async def _sync_day(self) -> None:
        day = quota_day(self._clock())
        if day == self._day:
            return
        self._day, self._used = day, 0
        if self._sm is not None:
            async with self._sm() as s:
                total = func.sum(LlmUsageDaily.tokens_in + LlmUsageDaily.tokens_out)
                used = await s.scalar(
                    select(func.coalesce(total, 0)).where(LlmUsageDaily.date == day)
                )
            self._used = int(used or 0)

    async def used(self) -> int:
        await self._sync_day()
        return self._used

    async def remaining(self) -> int:
        return max(0, self.limit - await self.used())

    async def degraded(self) -> bool:
        return await self.used() >= DEGRADED_AT * self.limit

    async def record(self, model: str, tokens_in: int, tokens_out: int) -> None:
        await self._sync_day()
        self._used += tokens_in + tokens_out
        if self._sm is None:
            return
        stmt = insert(LlmUsageDaily).values(
            date=self._day, model=model, requests=1, tokens_in=tokens_in, tokens_out=tokens_out
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["date", "model"],
            set_={
                "requests": LlmUsageDaily.requests + 1,
                "tokens_in": LlmUsageDaily.tokens_in + tokens_in,
                "tokens_out": LlmUsageDaily.tokens_out + tokens_out,
            },
        )
        async with self._sm() as s, s.begin():
            await s.execute(stmt)
