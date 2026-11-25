"""Circuit breaker per model: 5 consecutive failures -> open for 60 s (section 19)."""

import time
from collections.abc import Callable

FAILS_TO_OPEN = 5
OPEN_FOR_S = 60.0


class CircuitBreaker:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def is_open(self, model: str) -> bool:
        until = self._open_until.get(model)
        if until is None:
            return False
        if self._clock() >= until:  # half-open: allow a trial call
            del self._open_until[model]
            self._fails[model] = FAILS_TO_OPEN - 1
            return False
        return True

    def success(self, model: str) -> None:
        self._fails[model] = 0
        self._open_until.pop(model, None)

    def failure(self, model: str) -> None:
        n = self._fails.get(model, 0) + 1
        self._fails[model] = n
        if n >= FAILS_TO_OPEN:
            self._open_until[model] = self._clock() + OPEN_FOR_S

    def all_open(self, models: list[str]) -> bool:
        return all(self.is_open(m) for m in models)
