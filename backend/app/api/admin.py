"""Admin REST (section 18 + 21). Reads are open (D11); takeover / hand back / staff
messages need the X-Admin-Passcode header. Pushes go to guest + admin sockets."""

import asyncio
import hmac
import uuid
from datetime import datetime, time

import structlog
from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel
from sqlalchemy import Float, cast, distinct, func, select

from app.api.errors import ApiError
from app.api.state import AppState, get_state
from app.core.dates import IST, today_ist
from app.llm.budget import quota_day
from app.models import Event, Handoff, Hold, LlmUsageDaily, Message, Quote, TripStateRow
from app.models import Session as SessionRow
from app.services.handoff import OPEN, WAIT_TIMEOUT_S, HandoffError, handoff_view

router = APIRouter()
log = structlog.get_logger()
METRICS_TICK_S = 10
HANDOFF_TICK_S = 10


def require_passcode(
    x_admin_passcode: str | None = Header(None), st: AppState = Depends(get_state)
) -> None:
    expected = st.services.settings.admin_passcode
    given = (x_admin_passcode or "").encode()
    if not expected or not hmac.compare_digest(given, expected.encode()):
        raise ApiError("UNAUTHORIZED", "Wrong or missing admin passcode.")


class StaffMessageIn(BaseModel):
    text: str


def _today_start(now: datetime) -> datetime:
    return datetime.combine(today_ist(now), time.min, IST)


async def compute_metrics(st: AppState) -> dict:
    now = st.services.clock()
    start = _today_start(now)
    sm = st.services.sm
    async with sm() as s:

        def count_events(type_: str):
            return (
                select(func.count())
                .select_from(Event)
                .where(Event.type == type_, Event.ts >= start)
            )

        sessions_today = await s.scalar(
            select(func.count()).select_from(SessionRow).where(SessionRow.created_at >= start)
        )
        median_ms = await s.scalar(
            select(func.percentile_cont(0.5).within_group(cast(Event.latency_ms, Float))).where(
                Event.type == "reply", Event.ts >= start
            )
        )
        per_session = (
            select(
                Message.session_id,
                (
                    func.extract(
                        "epoch", func.max(Message.created_at) - func.min(Message.created_at)
                    )
                ).label("secs"),
            )
            .where(Message.created_at >= start)
            .group_by(Message.session_id)
            .having(func.count() > 1)
            .subquery()
        )
        avg_chat_s = await s.scalar(select(func.avg(per_session.c.secs)))
        handoffs = await s.scalar(count_events("handoff_requested"))
        errors = await s.scalar(count_events("error"))
        grounding_blocks = await s.scalar(
            count_events("grounding_check").where(Event.data["passed"].astext == "false")
        )
        inquiry = await s.scalar(
            select(func.count(distinct(Event.session_id))).where(
                Event.type == "guest_message", Event.ts >= start
            )
        )
        quoted = await s.scalar(
            select(func.count(distinct(Quote.session_id))).where(Quote.created_at >= start)
        )
        held = await s.scalar(
            select(func.count(distinct(Hold.session_id))).where(Hold.created_at >= start)
        )
        paid = await s.scalar(
            select(func.count(distinct(Hold.session_id))).where(
                Hold.created_at >= start, Hold.status == "paid"
            )
        )
        tokens = await s.execute(
            select(
                func.coalesce(func.sum(LlmUsageDaily.tokens_in), 0),
                func.coalesce(func.sum(LlmUsageDaily.tokens_out), 0),
                func.coalesce(func.sum(LlmUsageDaily.requests), 0),
            ).where(LlmUsageDaily.date == quota_day(now))
        )
        tin, tout, reqs = tokens.one()
    budget = st.services.settings.daily_token_budget
    used = int(tin) + int(tout)
    llm = st.services.llm
    return {
        "range": "today",
        "as_of": now.isoformat(),
        "sessions_today": sessions_today,
        "active_sessions": await st.guard.active_count(now),
        "session_cap": st.guard.cap,
        "median_reply_ms": int(median_ms) if median_ms is not None else None,
        "avg_chat_seconds": int(avg_chat_s) if avg_chat_s is not None else None,
        "llm": {
            "requests": int(reqs),
            "tokens_used": used,
            "budget": budget,
            "budget_left": max(0, budget - used),
            "degraded": bool(llm and await llm.unavailable()) or llm is None,
        },
        "handoffs": handoffs,
        "grounding_blocks": grounding_blocks,
        "errors": errors,
        "funnel": {"inquiry": inquiry, "quote": quoted, "hold": held, "paid": paid},
    }


@router.get("/metrics")
async def metrics(range: str = Query("today"), st: AppState = Depends(get_state)) -> dict:
    return await compute_metrics(st)


@router.get("/sessions")
async def sessions(limit: int = Query(50, ge=1, le=200), st: AppState = Depends(get_state)) -> dict:
    async with st.services.sm() as s:
        counts = (
            select(Message.session_id, func.count().label("n"))
            .group_by(Message.session_id)
            .subquery()
        )
        rows = (
            await s.execute(
                select(SessionRow, TripStateRow.state, counts.c.n)
                .outerjoin(TripStateRow, TripStateRow.session_id == SessionRow.id)
                .outerjoin(counts, counts.c.session_id == SessionRow.id)
                .order_by(SessionRow.last_active_at.desc())
                .limit(limit)
            )
        ).all()
    ids = [sess.id for sess, _, _ in rows]
    async with st.services.sm() as s:
        open_h = (
            await s.scalars(
                select(Handoff).where(Handoff.session_id.in_(ids), Handoff.status.in_(OPEN))
            )
        ).all()
    by_sid = {h.session_id: handoff_view(h) for h in open_h}
    out = []
    for sess, state, n in rows:
        state = state or {}
        dest = state.get("destination") or {}
        out.append(
            {
                "session_id": str(sess.id),
                "created_at": sess.created_at.isoformat(),
                "last_active_at": sess.last_active_at.isoformat(),
                "mode": sess.mode,
                "status": sess.status,
                "guest_name": sess.guest_name,
                "guest_phone": sess.guest_phone_masked,
                "messages": n or 0,
                "stage": state.get("stage", "discover"),
                "destination": dest.get("area") or dest.get("region"),
                "check_in": state.get("check_in"),
                "check_out": state.get("check_out"),
                "quote_total_paise": (state.get("quote") or {}).get("total_paise"),
                "handoff": by_sid.get(sess.id),
            }
        )
    return {"sessions": out}


@router.get("/sessions/{session_id}/trace")
async def trace(session_id: uuid.UUID, st: AppState = Depends(get_state)) -> dict:
    async with st.services.sm() as s:
        rows = (
            await s.scalars(
                select(Event)
                .where(Event.session_id == session_id, Event.type == "turn_trace")
                .order_by(Event.ts)
            )
        ).all()
    return {
        "session_id": str(session_id),
        "turns": [
            {
                "turn_id": str(e.turn_id),
                "ts": e.ts.isoformat(),
                "latency_ms": e.latency_ms,
                **(e.data or {}),
            }
            for e in rows
        ],
    }


@router.get("/events")
async def events(
    session_id: uuid.UUID | None = None,
    type: str | None = None,
    limit: int = Query(100, ge=1, le=200),
    st: AppState = Depends(get_state),
) -> dict:
    q = select(Event).order_by(Event.id.desc()).limit(limit)
    if session_id:
        q = q.where(Event.session_id == session_id)
    if type:
        q = q.where(Event.type == type)
    async with st.services.sm() as s:
        rows = (await s.scalars(q)).all()
    return {
        "events": [
            {
                "id": e.id,
                "ts": e.ts.isoformat(),
                "session_id": str(e.session_id) if e.session_id else None,
                "turn_id": str(e.turn_id) if e.turn_id else None,
                "actor": e.actor,
                "type": e.type,
                "data": e.data,
                "latency_ms": e.latency_ms,
                "tokens_in": e.tokens_in,
                "tokens_out": e.tokens_out,
                "model": e.model,
                "prompt_version": e.prompt_version,
            }
            for e in rows
        ]
    }


@router.get("/handoffs")
async def handoffs(st: AppState = Depends(get_state)) -> dict:
    """Open handoffs (waiting + active) for the "Needs human" queue."""
    return {"handoffs": await st.handoffs.queue()}


async def _guarded(coro):
    try:
        return await coro
    except HandoffError as e:
        raise ApiError(e.code, e.message) from e


async def _updated(st: AppState, sid: uuid.UUID, mode: str) -> None:
    await st.registry.to_admins({"type": "session_updated", "session_id": str(sid), "mode": mode})


@router.post("/sessions/{session_id}/takeover", dependencies=[Depends(require_passcode)])
async def takeover(session_id: uuid.UUID, st: AppState = Depends(get_state)) -> dict:
    h = await _guarded(st.handoffs.takeover(session_id))
    await st.registry.to_session(session_id, {"type": "staff_joined", "name": h["staff_name"]})
    await _updated(st, session_id, "human")
    return h


@router.post("/sessions/{session_id}/handback", dependencies=[Depends(require_passcode)])
async def handback(session_id: uuid.UUID, st: AppState = Depends(get_state)) -> dict:
    out = await _guarded(st.handoffs.handback(session_id))
    await st.registry.to_session(session_id, {"type": "staff_left"})
    await _updated(st, session_id, "ai")
    return out


@router.post("/sessions/{session_id}/message", dependencies=[Depends(require_passcode)])
async def staff_message(
    session_id: uuid.UUID, body: StaffMessageIn, st: AppState = Depends(get_state)
) -> dict:
    out = await _guarded(st.handoffs.staff_message(session_id, body.text))
    await st.registry.to_session(
        session_id, {"type": "staff_message", "text": out["text"], "name": out["name"]}
    )
    return out


async def expire_handoffs(st: AppState, timeout_s: int = WAIT_TIMEOUT_S) -> int:
    """One pass of the 2-minute rule; tells guests and admins. Returns how many timed out."""
    expired = await st.handoffs.expire_waiting(timeout_s)
    for x in expired:
        sid = x["session_id"]
        await st.registry.to_session(
            sid,
            {
                "type": "assistant_message",
                "turn_id": None,
                "text": x["text"],
                "cards": [],
                "chips": [],
                "tools": [],
            },
        )
        await st.registry.to_admins(
            {
                "type": "session_updated",
                "session_id": str(sid),
                "handoff_status": "timed_out",
            }
        )
    return len(expired)


async def handoff_loop(st: AppState) -> None:
    while True:
        await asyncio.sleep(HANDOFF_TICK_S)
        try:
            await expire_handoffs(st)
        except Exception as exc:
            log.error("handoff_expiry_failed", error=str(exc))


async def metrics_loop(st: AppState) -> None:
    """Push metrics to open admin dashboards every 10 s (only when someone is watching)."""
    while True:
        await asyncio.sleep(METRICS_TICK_S)
        if not st.registry.admins:
            continue
        try:
            await st.registry.to_admins(
                {"type": "metrics_tick", "metrics": await compute_metrics(st)}
            )
        except Exception as exc:
            log.error("metrics_tick_failed", error=str(exc))
