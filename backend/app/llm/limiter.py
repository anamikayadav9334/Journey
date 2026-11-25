"""Per-model RPM token bucket with a bounded queue (D14, section 19).

Reservation style: a request takes a token immediately (the bucket may go negative)
and sleeps until its token "exists". If that wait would exceed `max_wait_s`, the
reservation is undone and RateLimited is raised -> friendly "busy" reply.
Single-threaded asyncio: no await between check and reserve, so no lock is needed.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable


class RateLimited(Exception):
    def __init__(self, model: str, wait_s: float):
        super().__init__(f"{model}: would wait {wait_s:.1f}s")
        self.model = model
        self.wait_s = wait_s


class TokenBucket:
    def __init__(self, rpm: int, clock: Callable[[], float] = time.monotonic):
        if rpm < 1:
            raise ValueError("rpm must be >= 1")
        self.capacity = float(rpm)
        self.rate = rpm / 60.0  # tokens per second
        self.tokens = float(rpm)
        self._clock = clock
        self._last = clock()

    def _refill(self) -> None:
        now = self._clock()
        self.tokens = min(self.capacity, self.tokens + (now - self._last) * self.rate)
        self._last = now

    def reserve(self, max_wait_s: float) -> float:
        """Take one token; return seconds to wait (0 = go now). Raise if too long."""
        self._refill()
        self.tokens -= 1
        wait = 0.0 if self.tokens >= 0 else -self.tokens / self.rate
        if wait > max_wait_s:
            self.tokens += 1
            raise RateLimited("", wait)
        return wait


OnQueued = Callable[[float], Awaitable[None]]


class Limiter:
    def __init__(
        self,
        rpm_by_model: dict[str, int],
        default_rpm: int = 10,
        max_wait_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._rpm = rpm_by_model
        self._default = default_rpm
        self._max_wait = max_wait_s
        self._clock = clock
        self._sleep = sleep
        self._buckets: dict[str, TokenBucket] = {}

    def bucket(self, model: str) -> TokenBucket:
        if model not in self._buckets:
            self._buckets[model] = TokenBucket(self._rpm.get(model, self._default), self._clock)
        return self._buckets[model]

    async def acquire(self, model: str, on_queued: OnQueued | None = None) -> float:
        try:
            wait = self.bucket(model).reserve(self._max_wait)
        except RateLimited as e:
            raise RateLimited(model, e.wait_s) from None
        if wait > 0:
            if on_queued:
                await on_queued(wait)
            await self._sleep(wait)
        return wait
