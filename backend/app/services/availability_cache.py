"""30 s availability cache (section 20); cleared per room on hold/payment/expiry."""

import time
from collections.abc import Callable
from datetime import date

TTL_S = 30.0
Key = tuple[int, date, date]  # room_type_id, check_in, check_out


class AvailabilityCache:
    def __init__(self, ttl_s: float = TTL_S, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_s
        self._clock = clock
        self._data: dict[Key, tuple[float, int, int]] = {}  # key -> (ts, nights_found, min_free)

    def get(self, key: Key) -> tuple[int, int] | None:
        hit = self._data.get(key)
        if not hit:
            return None
        ts, n, free = hit
        if self._clock() - ts > self._ttl:
            del self._data[key]
            return None
        return n, free

    def put(self, key: Key, nights_found: int, min_free: int) -> None:
        self._data[key] = (self._clock(), nights_found, min_free)

    def invalidate_room(self, room_type_id: int) -> None:
        for k in [k for k in self._data if k[0] == room_type_id]:
            del self._data[k]

    def clear(self) -> None:
        self._data.clear()
