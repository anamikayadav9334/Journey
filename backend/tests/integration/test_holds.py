"""Holds (11.4): atomic + concurrent-safe, idempotent, expiry, demo payment."""

import asyncio
import re
import uuid
from datetime import timedelta

from sqlalchemy import select, text

from app.models import Event, Hold
from app.services.holds import expire_holds, pay_hold
from app.tools.registry import run_tool
from tests.support import plain_midweek

CASA_POOL = "casa-azul-villas/private-pool-villa"
CASA_GARDEN = "casa-azul-villas/garden-suite"
CASA_FAMILY = "casa-azul-villas/family-pool-villa"


async def quote(env, session_id, room, adults=2, units=1):
    ci, co = plain_midweek(env.today)
    r = await run_tool(env.ctx_for(session_id), "calculate_price",
                       {"session_id": str(session_id), "room_type_id": env.room(room),
                        "check_in": ci.isoformat(), "check_out": co.isoformat(),
                        "adults": adults, "units": units})  # fmt: skip
    assert r.ok, r.error
    return r.data["quote_id"]


async def hold(env, session_id, quote_id, key=None):
    return await run_tool(env.ctx_for(session_id), "create_booking_hold",
                          {"session_id": str(session_id), "quote_id": quote_id,
                           "idempotency_key": key or uuid.uuid4().hex})  # fmt: skip


async def inv(env, room) -> list[tuple[int, int, int]]:
    ci, co = plain_midweek(env.today)
    async with env.sm() as s:
        rows = await s.execute(
            text("SELECT units_total, units_held, units_booked FROM inventory "
                 "WHERE room_type_id=:r AND date>=:ci AND date<:co ORDER BY date"),
            {"r": env.room(room), "ci": ci, "co": co},
        )  # fmt: skip
        return [tuple(r) for r in rows]


async def test_hold_takes_units_and_invalidates_cache(env):
    ci, co = plain_midweek(env.today)
    env.ctx.availability.put((env.room(CASA_POOL), ci, co), 2, 2)
    q = await quote(env, env.session_id, CASA_POOL)
    r = await hold(env, env.session_id, q)
    assert r.ok and r.data["status"] == "active" and r.data["reused"] is False
    assert await inv(env, CASA_POOL) == [(2, 1, 0), (2, 1, 0)]
    assert env.ctx.availability.get((env.room(CASA_POOL), ci, co)) is None
    async with env.sm() as s:
        assert await s.scalar(select(Event.id).where(Event.type == "hold_created"))


async def test_hold_is_idempotent(env):
    q = await quote(env, env.session_id, CASA_POOL)
    a = await hold(env, env.session_id, q, key="key-aaaaaaaa")
    b = await hold(env, env.session_id, q, key="key-aaaaaaaa")
    c = await hold(env, env.session_id, q, key="key-bbbbbbbb")  # double click, new key
    assert a.data["hold_id"] == b.data["hold_id"] == c.data["hold_id"]
    assert b.data["reused"] and c.data["reused"]
    assert await inv(env, CASA_POOL) == [(2, 1, 0), (2, 1, 0)]


async def test_hold_rejects_expired_or_foreign_quote(env):
    q = await quote(env, env.session_id, CASA_POOL)
    later = env.ctx.now() + timedelta(minutes=31)
    late_ctx = env.ctx_for(env.session_id, clock=lambda: later)
    r = await run_tool(late_ctx, "create_booking_hold", {"session_id": str(env.session_id),
                       "quote_id": q, "idempotency_key": uuid.uuid4().hex})  # fmt: skip
    assert r.error.code == "VALIDATION" and "expired" in r.error.message
    other = await env.new_session()
    r = await hold(env, other, q)
    assert r.error.code == "NOT_FOUND"
    assert await inv(env, CASA_POOL) == [(2, 0, 0), (2, 0, 0)]


async def test_concurrent_holds_last_unit_exactly_one_wins(env):
    """Phase 3 'done when': 2 parallel holds, 1 unit -> exactly 1 succeeds."""
    s1, s2 = await env.new_session(), await env.new_session()
    q1, q2 = await quote(env, s1, CASA_FAMILY), await quote(env, s2, CASA_FAMILY)
    r1, r2 = await asyncio.gather(hold(env, s1, q1), hold(env, s2, q2))
    assert sorted([r1.ok, r2.ok]) == [False, True]
    loser = r1 if not r1.ok else r2
    assert loser.error.code == "SOLD_OUT"
    assert await inv(env, CASA_FAMILY) == [(1, 1, 0), (1, 1, 0)]


async def test_concurrent_holds_many_contenders(env):
    sessions = [await env.new_session() for _ in range(6)]
    quotes = [await quote(env, s, CASA_GARDEN) for s in sessions]
    results = await asyncio.gather(
        *(hold(env, s, q) for s, q in zip(sessions, quotes, strict=True))
    )
    assert sum(r.ok for r in results) == 3  # Garden Suite has 3 units
    assert {r.error.code for r in results if not r.ok} == {"SOLD_OUT"}
    assert await inv(env, CASA_GARDEN) == [(3, 3, 0), (3, 3, 0)]


async def test_double_send_same_key_in_parallel(env):
    q = await quote(env, env.session_id, CASA_POOL)
    rs = await asyncio.gather(*(hold(env, env.session_id, q, key="same-key-123") for _ in range(3)))
    assert all(r.ok for r in rs)
    assert len({r.data["hold_id"] for r in rs}) == 1
    assert await inv(env, CASA_POOL) == [(2, 1, 0), (2, 1, 0)]


async def test_split_hold_takes_two_units(env):
    q = await quote(env, env.session_id, CASA_GARDEN, adults=4, units=2)
    assert (await hold(env, env.session_id, q)).ok
    assert await inv(env, CASA_GARDEN) == [(3, 2, 0), (3, 2, 0)]


async def test_expiry_releases_units(env):
    q = await quote(env, env.session_id, CASA_POOL)
    h = (await hold(env, env.session_id, q)).data
    assert await expire_holds(env.sm, env.ctx.now()) == []  # not yet
    expired = await expire_holds(env.sm, env.ctx.now() + timedelta(hours=24, seconds=1))
    assert expired == [{"hold_id": h["hold_id"], "room_type_id": env.room(CASA_POOL)}]
    assert await inv(env, CASA_POOL) == [(2, 0, 0), (2, 0, 0)]
    async with env.sm() as s:
        assert (await s.get(Hold, uuid.UUID(h["hold_id"]))).status == "expired"
        assert await s.scalar(select(Event.id).where(Event.type == "hold_expired"))
    assert await expire_holds(env.sm, env.ctx.now() + timedelta(days=2)) == []


async def test_payment_fail_keeps_hold_then_success_books(env):
    """Eval 20: payment fail -> hold remains; retry succeeds."""
    q = await quote(env, env.session_id, CASA_POOL)
    hid = uuid.UUID((await hold(env, env.session_id, q)).data["hold_id"])
    now = env.ctx.now()

    failed = await pay_hold(env.sm, hold_id=hid, outcome="failed", now=now)
    assert failed["status"] == "active"
    assert await inv(env, CASA_POOL) == [(2, 1, 0), (2, 1, 0)]

    ok = await pay_hold(env.sm, hold_id=hid, outcome="success", now=now)
    assert ok["status"] == "paid" and re.fullmatch(r"JRN-[A-Z2-9]{6}", ok["reference"])
    assert await inv(env, CASA_POOL) == [(2, 0, 1), (2, 0, 1)]

    again = await pay_hold(env.sm, hold_id=hid, outcome="success", now=now)
    assert again["reference"] == ok["reference"] and again["reused"]
    assert await inv(env, CASA_POOL) == [(2, 0, 1), (2, 0, 1)]
    # a paid hold is never expired
    assert await expire_holds(env.sm, now + timedelta(days=2)) == []


async def test_payment_on_expired_hold_rejected(env):
    from app.tools.base import ToolFailure

    q = await quote(env, env.session_id, CASA_POOL)
    hid = uuid.UUID((await hold(env, env.session_id, q)).data["hold_id"])
    try:
        await pay_hold(env.sm, hold_id=hid, outcome="success",
                       now=env.ctx.now() + timedelta(hours=25))  # fmt: skip
        raise AssertionError("expected ToolFailure")
    except ToolFailure as e:
        assert e.code == "VALIDATION"
