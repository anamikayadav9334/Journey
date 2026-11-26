"""Tool registry + runner: validate input, 3 s timeout, typed result, tool_call event."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ValidationError

from app.schemas.tools import (
    CalculatePriceIn,
    CheckAvailabilityIn,
    CreateBookingHoldIn,
    EscalateIn,
    GetPolicyIn,
    GetRoomDetailsIn,
    IdentifyImageIn,
    SearchPropertiesIn,
    ToolError,
    ToolResult,
)
from app.services.audit import record_event
from app.tools.base import ToolContext, ToolFailure
from app.tools.calculate_price import calculate_price
from app.tools.check_availability import check_availability
from app.tools.create_booking_hold import create_booking_hold
from app.tools.escalate_to_human import escalate_to_human
from app.tools.get_policy import get_policy
from app.tools.get_room_details import get_room_details
from app.tools.identify_property_from_image import identify_property_from_image
from app.tools.search_properties import search_properties

log = structlog.get_logger()


@dataclass(frozen=True)
class ToolSpec:
    name: str
    input_model: type[BaseModel]
    fn: Callable[[ToolContext, Any], Awaitable[dict]]
    writes: bool = False  # DB writes are never cancelled mid-transaction (see run_tool)


# Writes that outlived the timeout keep running here (strong refs so they aren't GC'd).
_background: set[asyncio.Task] = set()


def _finish_in_background(task: asyncio.Task, name: str) -> None:
    _background.add(task)

    def done(t: asyncio.Task) -> None:
        _background.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning("late_write_failed", tool=name, error=type(t.exception()).__name__)
        else:
            log.info("late_write_finished", tool=name)

    task.add_done_callback(done)


async def _run_with_budget(spec: "ToolSpec", ctx: ToolContext, inp: Any) -> dict:
    """Read tools are cancelled at the budget. Write tools are *shielded*: the caller gets
    TIMEOUT on time, but the transaction finishes or rolls back cleanly in the background
    (holds are idempotent, so a retry returns the same hold)."""
    if not spec.writes:
        async with asyncio.timeout(ctx.timeout_s):
            return await spec.fn(ctx, inp)
    task = asyncio.ensure_future(spec.fn(ctx, inp))
    try:
        async with asyncio.timeout(ctx.timeout_s):
            return await asyncio.shield(task)
    except TimeoutError:
        _finish_in_background(task, spec.name)
        raise


TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec("search_properties", SearchPropertiesIn, search_properties),
        ToolSpec("check_availability", CheckAvailabilityIn, check_availability),
        ToolSpec("get_room_details", GetRoomDetailsIn, get_room_details),
        ToolSpec("calculate_price", CalculatePriceIn, calculate_price, writes=True),  # quote row
        ToolSpec("get_policy", GetPolicyIn, get_policy),
        ToolSpec("create_booking_hold", CreateBookingHoldIn, create_booking_hold, writes=True),
        ToolSpec("identify_property_from_image", IdentifyImageIn, identify_property_from_image),
        ToolSpec("escalate_to_human", EscalateIn, escalate_to_human, writes=True),
    ]
}


def _fail(code: str, message: str) -> ToolResult:
    return ToolResult(ok=False, error=ToolError(code=code, message=message))


async def run_tool(
    ctx: ToolContext,
    name: str,
    raw_input: dict | BaseModel,
    *,
    registry: dict[str, ToolSpec] | None = None,
) -> ToolResult:
    spec = (registry or TOOLS).get(name)
    started = time.perf_counter()
    if spec is None:
        result = _fail("NOT_FOUND", f"unknown tool {name}")
    else:
        try:
            inp = (
                raw_input
                if isinstance(raw_input, spec.input_model)
                else spec.input_model.model_validate(
                    raw_input.model_dump() if isinstance(raw_input, BaseModel) else raw_input
                )
            )
            data = await _run_with_budget(spec, ctx, inp)
            result = ToolResult(ok=True, data=data)
        except ValidationError as e:
            result = _fail("VALIDATION", e.errors(include_url=False)[0]["msg"])
        except ToolFailure as e:
            result = _fail(e.code, e.message)
        except TimeoutError:
            result = _fail("TIMEOUT", f"{name} took longer than {ctx.timeout_s}s")
        except Exception as e:  # never leak a crash into the turn
            log.exception("tool_crashed", tool=name)
            result = _fail("INTERNAL", type(e).__name__)
    latency_ms = int((time.perf_counter() - started) * 1000)
    event = dict(
        type="tool_call",
        actor="bot",
        session_id=ctx.session_id,
        turn_id=ctx.turn_id,
        latency_ms=latency_ms,
        data={
            "tool": name,
            "input": jsonable_encoder(raw_input),
            "ok": result.ok,
            "error": result.error.model_dump() if result.error else None,
        },
    )
    if ctx.pending_events is not None:
        ctx.pending_events.append(event)
    else:
        await record_event(ctx.sessionmaker, **event)
    return result
