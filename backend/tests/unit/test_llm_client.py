"""LLM plumbing with a fake backend: limiter, budget, breaker, retries, fallback, deadline."""

import asyncio
import random
import time
from datetime import UTC, datetime

import pytest

from app.llm.breaker import FAILS_TO_OPEN, CircuitBreaker
from app.llm.budget import DailyBudget, quota_day
from app.llm.client import BackendError, LLMClient, LLMRequest, LLMUnavailable
from app.llm.limiter import Limiter, RateLimited, TokenBucket


class Clock:
    def __init__(self, t: float = 0.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


# ---------------------------------------------------------------- limiter


def test_token_bucket_reserve_and_refill():
    clock = Clock()
    b = TokenBucket(rpm=2, clock=clock)
    assert b.reserve(10) == 0 and b.reserve(10) == 0  # burst of 2
    assert b.reserve(40) == pytest.approx(30)  # next token in 30 s
    with pytest.raises(RateLimited):
        b.reserve(10)  # would need 60 s
    clock.t = 120
    assert b.reserve(10) == 0


async def test_limiter_queues_then_rejects():
    clock, slept, queued = Clock(), [], []

    async def sleep(s):
        slept.append(s)

    async def on_queued(eta):
        queued.append(eta)

    lim = Limiter({"m": 60}, max_wait_s=10, clock=clock, sleep=sleep)
    for _ in range(60):
        await lim.acquire("m")
    assert await lim.acquire("m", on_queued) == pytest.approx(1.0)  # 1 token/s
    assert queued == [pytest.approx(1.0)] and slept == [pytest.approx(1.0)]
    for _ in range(9):
        await lim.acquire("m")
    with pytest.raises(RateLimited) as e:
        await lim.acquire("m")
    assert e.value.model == "m"


# ---------------------------------------------------------------- budget + breaker


async def test_budget_degraded_at_80_percent_and_resets_daily():
    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    b = DailyBudget(None, 1000, clock=lambda: now)
    await b.record("m", 500, 299)
    assert not await b.degraded()
    await b.record("m", 1, 0)
    assert await b.degraded() and await b.remaining() == 200
    now = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)  # new Pacific day (01:00 PT)
    assert await b.used() == 0


def test_quota_day_is_pacific():
    # 07:00 UTC on 26 Nov = 23:00 PT on 25 Nov
    assert str(quota_day(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))) == "2026-11-25"


def test_breaker_opens_after_5_and_half_opens():
    clock = Clock()
    br = CircuitBreaker(clock=clock)
    for _ in range(FAILS_TO_OPEN):
        br.failure("m")
    assert br.is_open("m")
    clock.t = 61
    assert not br.is_open("m")  # trial allowed
    br.failure("m")
    assert br.is_open("m")  # one more failure re-opens
    clock.t = 200
    assert not br.is_open("m")
    br.success("m")
    assert not br.is_open("m")


# ---------------------------------------------------------------- client


class FakeBackend:
    """Per-model script of outcomes: a string = success text, a BackendError = failure."""

    def __init__(self, script: dict[str, list]):
        self.script = script
        self.calls: list[str] = []

    async def generate(self, model, req):
        self.calls.append(model)
        outcome = self.script[model].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if outcome == "SLOW":
            await asyncio.sleep(10)
        return outcome, 10, 5


def make_client(script, **kw):
    events = []

    async def sink(**e):
        events.append(e)

    async def no_sleep(_):
        return None

    client = LLMClient(
        FakeBackend(script),
        models={"understand": "lite", "respond": "flash"},
        fallback_model="fb",
        limiter=Limiter({}, default_rpm=1000),
        budget=DailyBudget(None, 10_000),
        breaker=CircuitBreaker(),
        call_timeout_s=kw.pop("call_timeout_s", 5),
        event_sink=sink,
        sleep=no_sleep,
        rng=random.Random(0),
    )
    return client, events


REQ = LLMRequest("understand", "sys", ["hi"], prompt_version="u1")


async def test_success_records_event_and_budget():
    c, events = make_client({"lite": ["ok"]})
    r = await c.call(REQ, session_id="s", turn_id="t")
    assert (r.text, r.model, r.fallback_used) == ("ok", "lite", False)
    assert events[0]["type"] == "llm_call" and events[0]["data"]["ok"]
    assert events[0]["prompt_version"] == "u1" and events[0]["tokens_in"] == 10
    assert await c.budget.used() == 15


async def test_retries_then_succeeds():
    c, events = make_client(
        {"lite": [BackendError("unavailable"), BackendError("rate_limited"), "ok"]}
    )
    r = await c.call(REQ)
    assert r.attempts == 3 and r.model == "lite"
    assert [e["data"]["error"] for e in events] == ["unavailable", "rate_limited", None]


async def test_falls_back_after_retries_429x3():
    """Eval 19: 429 x3 -> fallback model."""
    c, _ = make_client({"lite": [BackendError("rate_limited")] * 3, "fb": ["from-fallback"]})
    r = await c.call(REQ)
    assert (r.text, r.model, r.fallback_used) == ("from-fallback", "fb", True)


async def test_bad_request_skips_retries_and_chain_reaches_other_step_model():
    c, _ = make_client(
        {
            "lite": [BackendError("bad_request")],
            "fb": [BackendError("bad_request")],
            "flash": ["ok"],
        }
    )
    r = await c.call(REQ)
    assert r.model == "flash"
    assert c.backend.calls == ["lite", "fb", "flash"]


async def test_all_fail_raises_unavailable():
    c, _ = make_client({m: [BackendError("unavailable")] * 3 for m in ("lite", "fb", "flash")})
    with pytest.raises(LLMUnavailable) as e:
        await c.call(REQ)
    assert e.value.reason == "unavailable"


async def test_timeout_moves_to_next_model_without_retry():
    c, _ = make_client({"lite": ["SLOW"], "fb": ["ok"]}, call_timeout_s=0.05)
    r = await c.call(REQ)
    assert r.model == "fb" and c.backend.calls == ["lite", "fb"]


async def test_deadline_stops_early():
    c, _ = make_client({"lite": ["ok"]})
    with pytest.raises(LLMUnavailable) as e:
        await c.call(REQ, deadline=time.monotonic() + 0.5)  # less than MIN_CALL_S left
    assert e.value.reason == "deadline" and c.backend.calls == []


async def test_breaker_open_model_is_skipped_and_unavailable_reported():
    c, _ = make_client({"fb": ["ok"]})
    for _ in range(FAILS_TO_OPEN):
        c.breaker.failure("lite")
    assert (await c.call(REQ)).model == "fb"
    for m in ("fb", "flash"):
        for _ in range(FAILS_TO_OPEN):
            c.breaker.failure(m)
    assert await c.unavailable()


async def test_rate_limited_locally_goes_to_fallback():
    c, events = make_client({"fb": ["ok"]})
    c.limiter = Limiter({"lite": 1}, max_wait_s=0.1)
    await c.limiter.acquire("lite")  # bucket now empty for ~60 s
    r = await c.call(REQ)
    assert r.model == "fb"
    assert events[0]["data"]["error"] == "rate_limited"


def test_vision_falls_back_to_respond_model():
    c, _ = make_client({})
    assert c.chain("vision")[0] == "flash"


async def test_gemini_transport_error_becomes_unavailable():
    """A DNS / connect failure inside the SDK must be a retryable BackendError, not a crash."""
    from app.llm.client import BackendError, GeminiBackend, LLMRequest

    class ConnectError(Exception):  # stands in for httpx's (not an OSError subclass)
        pass

    gb = GeminiBackend.__new__(GeminiBackend)
    gb._thinking_budget = -1
    gb._no_thinking_cfg = set()

    async def boom(**_):
        raise ConnectError("nodename nor servname provided")

    gb._client = type("C", (), {"aio": type("A", (), {"models": type("M", (), {
        "generate_content": staticmethod(boom)})})})()  # fmt: skip
    try:
        await gb.generate("m", LLMRequest(step="understand", system="s", contents=["hi"]))
    except BackendError as e:
        assert e.kind == "unavailable"
    else:
        raise AssertionError("expected BackendError")
