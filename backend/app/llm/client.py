"""Gemini wrapper (D5, section 19): limiter -> call with timeout -> retries with backoff +
jitter on 429/503/timeout -> fallback model -> LLMUnavailable (caller uses a template).
Every attempt is reported to an event sink as an `llm_call` event."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog

from app.llm.breaker import CircuitBreaker
from app.llm.budget import DailyBudget
from app.llm.limiter import Limiter, OnQueued, RateLimited

log = structlog.get_logger()
BACKOFF_S = (0.5, 1.5)  # two retries
RETRYABLE = {"rate_limited", "unavailable", "timeout"}
MIN_CALL_S = 1.5  # don't start a call with less time than this left in the turn


class BackendError(Exception):
    """Raised by a backend. kind: rate_limited | unavailable | timeout | bad_request."""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.detail = message


class LLMUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # rate_limited | unavailable | timeout | bad_request | breaker_open


@dataclass
class LLMRequest:
    step: str  # understand | respond | vision
    system: str
    contents: list[Any]
    json_schema: dict | None = None
    temperature: float = 0.0
    max_output_tokens: int = 1024
    prompt_version: str | None = None


@dataclass
class LLMResponse:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    attempts: int
    fallback_used: bool = False
    meta: dict = field(default_factory=dict)


class Backend(Protocol):
    async def generate(self, model: str, req: LLMRequest) -> tuple[str, int, int]: ...


EventSink = Callable[..., Awaitable[None]]


async def _no_events(**_: Any) -> None:
    return None


class LLMClient:
    def __init__(
        self,
        backend: Backend,
        *,
        models: dict[str, str],  # step -> model
        fallback_model: str | None,
        limiter: Limiter,
        budget: DailyBudget,
        breaker: CircuitBreaker | None = None,
        call_timeout_s: float = 8.0,
        event_sink: EventSink = _no_events,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ):
        self.backend = backend
        self.models = models
        self.fallback = fallback_model
        self.limiter = limiter
        self.budget = budget
        self.breaker = breaker or CircuitBreaker()
        self.call_timeout_s = call_timeout_s
        self.event_sink = event_sink
        self._sleep = sleep
        self._rng = rng or random.Random()

    def chain(self, step: str) -> list[str]:
        """primary -> configured fallback -> the other steps' models (each has its own quota)."""
        primary = self.models.get(step)
        if not primary and step == "vision":
            primary = self.models.get("respond")  # Gemini Flash models accept images
        if not primary:
            raise LLMUnavailable("not_configured")
        others = [m for k, m in self.models.items() if k != step and k != "vision"]
        return list(dict.fromkeys([m for m in (primary, self.fallback, *others) if m]))

    async def unavailable(self) -> bool:
        """True when every model is circuit-broken or the daily budget is nearly spent."""
        models = list(dict.fromkeys([*self.models.values(), self.fallback]))
        return await self.budget.degraded() or self.breaker.all_open([m for m in models if m])

    async def call(
        self,
        req: LLMRequest,
        *,
        session_id=None,
        turn_id=None,
        on_queued: OnQueued | None = None,
        deadline: float | None = None,  # time.monotonic() by which we must have an answer
    ) -> LLMResponse:
        last_reason = "unavailable"
        attempts = 0

        def time_left() -> float:
            return float("inf") if deadline is None else deadline - time.monotonic()

        for i, model in enumerate(self.chain(req.step)):
            if self.breaker.is_open(model):
                last_reason = "breaker_open"
                continue
            for retry in range(len(BACKOFF_S) + 1):
                if time_left() < MIN_CALL_S:
                    raise LLMUnavailable("deadline")
                try:
                    await self.limiter.acquire(model, on_queued)
                except RateLimited:
                    last_reason = "rate_limited"
                    await self._event(req, model, session_id, turn_id, error="rate_limited")
                    break  # don't queue twice on one model: try the fallback
                attempts += 1
                started = time.perf_counter()
                try:
                    async with asyncio.timeout(min(self.call_timeout_s, time_left())):
                        text, tin, tout = await self.backend.generate(model, req)
                except TimeoutError:
                    err = BackendError("timeout")
                except BackendError as e:
                    err = e
                else:
                    ms = int((time.perf_counter() - started) * 1000)
                    self.breaker.success(model)
                    await self.budget.record(model, tin, tout)
                    await self._event(req, model, session_id, turn_id, latency_ms=ms,
                                      tokens_in=tin, tokens_out=tout, fallback=i > 0)  # fmt: skip
                    return LLMResponse(text, model, tin, tout, ms, attempts, fallback_used=i > 0)
                ms = int((time.perf_counter() - started) * 1000)
                self.breaker.failure(model)
                last_reason = err.kind
                await self._event(req, model, session_id, turn_id, latency_ms=ms, error=err.kind,
                                  detail=getattr(err, "detail", ""))  # fmt: skip
                if err.kind not in RETRYABLE or retry == len(BACKOFF_S):
                    break
                if err.kind == "timeout":
                    break  # a slow model rarely speeds up on retry: try the next model
                await self._sleep(BACKOFF_S[retry] + self._rng.uniform(0, 0.25))
        raise LLMUnavailable(last_reason)

    async def _event(self, req: LLMRequest, model: str, session_id, turn_id, *,
                     latency_ms: int | None = None, tokens_in: int | None = None,
                     tokens_out: int | None = None, error: str | None = None,
                     fallback: bool = False, detail: str = "") -> None:  # fmt: skip
        data = {"step": req.step, "ok": error is None, "error": error, "fallback": fallback}
        if error and detail:
            data["detail"] = detail[:200]  # provider's message (never contains the key)
        try:
            await self.event_sink(
                type="llm_call",
                actor="bot",
                session_id=session_id,
                turn_id=turn_id,
                latency_ms=latency_ms,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                model=model,
                prompt_version=req.prompt_version,
                data=data,
            )
        except Exception as exc:  # logging must never break a turn
            log.error("llm_event_failed", error=str(exc))


class GeminiBackend:
    """google-genai async client. Errors are mapped to BackendError kinds."""

    def __init__(self, api_key: str, thinking_budget: int = 0):
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._key = api_key
        self._thinking_budget = thinking_budget
        self._no_thinking_cfg: set[str] = set()  # models that reject the thinking config

    def _config(self, model: str, req: LLMRequest):
        from google.genai import types

        cfg: dict[str, Any] = {
            "system_instruction": req.system,
            "temperature": req.temperature,
            "max_output_tokens": req.max_output_tokens,
        }
        if req.json_schema is not None:
            cfg["response_mime_type"] = "application/json"
            cfg["response_schema"] = req.json_schema
        if self._thinking_budget >= 0 and model not in self._no_thinking_cfg:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=self._thinking_budget)
        return types.GenerateContentConfig(**cfg)

    @staticmethod
    def _contents(req: LLMRequest) -> list:
        """Our neutral parts -> Gemini parts ({"image_bytes", "mime"} becomes an image part)."""
        from google.genai import types

        out = []
        for c in req.contents:
            if isinstance(c, dict) and "image_bytes" in c:
                out.append(types.Part.from_bytes(data=c["image_bytes"], mime_type=c["mime"]))
            else:
                out.append(c)
        return out

    async def generate(self, model: str, req: LLMRequest) -> tuple[str, int, int]:
        from google.genai import errors

        for _ in range(2):
            try:
                r = await self._client.aio.models.generate_content(
                    model=model, contents=self._contents(req), config=self._config(model, req)
                )
            except errors.APIError as e:
                code = getattr(e, "code", 0) or 0
                msg = str(e).replace(self._key, "***") if self._key else str(e)
                thinking_on = self._thinking_budget >= 0 and model not in self._no_thinking_cfg
                if code == 400 and thinking_on:
                    # Some models reject a thinking budget with a generic 400: remember that
                    # and retry once without it.
                    self._no_thinking_cfg.add(model)
                    continue
                if code == 429:
                    raise BackendError("rate_limited", msg[:200]) from None
                if code in (500, 502, 503, 504):
                    raise BackendError("unavailable", msg[:200]) from None
                raise BackendError("bad_request", msg[:200]) from None
            except (TimeoutError, ConnectionError, OSError) as e:
                raise BackendError("unavailable", type(e).__name__) from None
            except Exception as e:  # SDK transport errors (e.g. httpx ConnectError, DNS)
                raise BackendError("unavailable", type(e).__name__) from None
            text = r.text or ""
            if not text.strip():
                raise BackendError("unavailable", "empty response")
            u = r.usage_metadata
            tin = (u.prompt_token_count or 0) if u else 0
            tout = (
                ((u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", 0) or 0))
                if u
                else 0
            )
            return text, tin, tout
        raise BackendError("bad_request", "thinking config rejected")
