"""Contract tests for tools 1–5 + the registry (real DB, freshly seeded)."""

import asyncio
from datetime import timedelta

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from app.core.dates import next_weekend
from app.models import Event, Quote
from app.tools.registry import TOOLS, ToolSpec, run_tool
from tests.support import plain_midweek, plain_weekend

CASA_POOL = "casa-azul-villas/private-pool-villa"
CASA_GARDEN = "casa-azul-villas/garden-suite"
CASA_FAMILY = "casa-azul-villas/family-pool-villa"
PALM_POOL = "palm-shade-villa/pool-cottage"


async def call(env, name, **inp):
    return await run_tool(env.ctx, name, inp)


# 1 ---------------------------------------------------------------- search_properties


async def test_search_private_pool_north_goa(env):
    r = await call(env, "search_properties", region="north goa", adults=3,
                   amenities_required=["private_pool"])  # fmt: skip
    assert r.ok
    ids = [c["room_type_id"] for c in r.data["candidates"]]
    assert ids == [env.room(PALM_POOL), env.room(CASA_POOL), env.room(CASA_FAMILY)]  # by price
    assert env.room(CASA_GARDEN) not in ids  # capacity 2 + shared pool only


async def test_search_no_private_pool_in_south_goa(env):
    r = await call(env, "search_properties", region="South Goa", adults=2,
                   amenities_required=["private_pool"])  # fmt: skip
    assert r.ok and r.data["count"] == 0


async def test_search_nightly_estimate_uses_rate_rules(env):
    ci, co = plain_weekend(env.today)
    r = await call(env, "search_properties", area="Assagao", adults=2,
                   check_in=ci.isoformat(), check_out=co.isoformat(),
                   budget_max_paise=1_900_000)  # fmt: skip
    by_id = {c["room_type_id"]: c for c in r.data["candidates"]}
    pool = by_id[env.room(PALM_POOL)]
    assert pool["nightly_paise"] == 1_943_500  # Fri + Sat both +15%
    assert pool["within_budget"] is False


# 2 ---------------------------------------------------------------- check_availability


async def test_availability_batched_and_planted_sold_out(env):
    fri, sun = next_weekend(env.today)
    r = await call(env, "check_availability",
                   room_type_ids=[env.room(CASA_FAMILY), env.room(CASA_POOL)],
                   check_in=fri.isoformat(), check_out=sun.isoformat())  # fmt: skip
    assert r.ok
    rooms = {x["room_type_id"]: x for x in r.data["rooms"]}
    assert rooms[env.room(CASA_FAMILY)] == {"room_type_id": env.room(CASA_FAMILY),
                                            "available": False, "min_units_free": 0}  # fmt: skip
    assert rooms[env.room(CASA_POOL)]["available"] is True
    assert rooms[env.room(CASA_POOL)]["min_units_free"] == 2
    assert env.ctx.availability.get((env.room(CASA_POOL), fri, sun)) == (2, 2)  # cached


async def test_availability_errors_and_horizon(env):
    ci = env.today + timedelta(days=1)
    r = await call(env, "check_availability", room_type_ids=[99999],
                   check_in=ci.isoformat(), check_out=(ci + timedelta(1)).isoformat())  # fmt: skip
    assert r.error.code == "NOT_FOUND"
    past = env.today - timedelta(days=2)
    r = await call(env, "check_availability", room_type_ids=[env.room(CASA_POOL)],
                   check_in=past.isoformat(), check_out=env.today.isoformat())  # fmt: skip
    assert r.error.code == "VALIDATION"
    far = env.today + timedelta(days=179)  # last nights fall outside the 180-day window
    far_out = far + timedelta(days=5)
    r = await call(env, "check_availability", room_type_ids=[env.room(CASA_POOL)],
                   check_in=far.isoformat(), check_out=far_out.isoformat())  # fmt: skip
    assert r.data["rooms"][0]["available"] is False


async def test_availability_rejects_reversed_dates(env):
    r = await call(env, "check_availability", room_type_ids=[env.room(CASA_POOL)],
                   check_in="2030-01-05", check_out="2030-01-02")  # fmt: skip
    assert r.error.code == "VALIDATION"


# 3 ---------------------------------------------------------------- get_room_details


async def test_room_details_unknown_fields_and_addons(env):
    r = await call(env, "get_room_details", room_type_id=env.room(CASA_POOL),
                   fields=["pool_heating", "private_pool", "hot_tub"])  # fmt: skip
    assert r.ok
    assert r.data["fields"] == [
        {"field": "pool_heating", "known": False},
        {"field": "private_pool", "known": True, "value": True},
        {"field": "hot_tub", "known": False},
    ]
    slugs = {a["slug"] for a in r.data["addons"]}
    assert {"breakfast", "airport-pickup", "private-chef-dinner", "late-checkout"} <= slugs
    assert "pet-fee" not in slugs and "extra-bed" not in slugs


async def test_extra_bed_only_for_family_cabin(env):
    cabin = await call(
        env, "get_room_details", room_type_id=env.room("pine-crest-lodge/family-cabin")
    )
    valley = await call(
        env, "get_room_details", room_type_id=env.room("pine-crest-lodge/valley-room")
    )
    assert "extra-bed" in {a["slug"] for a in cabin.data["addons"]}
    assert "extra-bed" not in {a["slug"] for a in valley.data["addons"]}


# 4 ---------------------------------------------------------------- calculate_price


async def test_price_golden_vector_persists_quote(env):
    ci, co = plain_midweek(env.today)
    r = await call(env, "calculate_price", session_id=str(env.session_id),
                   room_type_id=env.room(CASA_POOL), check_in=ci.isoformat(),
                   check_out=co.isoformat(), adults=4, addon_slugs=["breakfast"])  # fmt: skip
    assert r.ok, r.error
    assert r.data["total_paise"] == 4_547_200
    b = r.data["breakdown"]
    assert (b["rooms_paise"], b["addons_paise"], b["tax_paise"]) == (3_700_000, 360_000, 487_200)
    assert b["tax_label"] == "Taxes (demo rate 12%)"
    async with env.sm() as s:
        q = await s.get(Quote, r.data["quote_id"])
    assert q.total_paise == 4_547_200
    ttl = q.valid_until - env.ctx.now()
    assert timedelta(minutes=29) < ttl <= timedelta(minutes=30)


async def test_price_validation_errors(env):
    ci, co = plain_midweek(env.today)
    base = dict(session_id=str(env.session_id), check_in=ci.isoformat(), check_out=co.isoformat())
    r = await call(env, "calculate_price", room_type_id=env.room(CASA_GARDEN), adults=5, **base)
    assert (r.error.code, r.error.message) == ("VALIDATION", "capacity_exceeded")
    r = await call(env, "calculate_price", room_type_id=env.room(CASA_POOL), adults=2,
                   addon_slugs=["pet-fee"], **base)  # fmt: skip
    assert r.error.code == "VALIDATION"
    r = await call(env, "calculate_price", room_type_id=99999, adults=2, **base)
    assert r.error.code == "NOT_FOUND"


async def test_price_two_units_split(env):
    ci, co = plain_midweek(env.today)
    r = await call(env, "calculate_price", session_id=str(env.session_id),
                   room_type_id=env.room(CASA_GARDEN), check_in=ci.isoformat(),
                   check_out=co.isoformat(), adults=4, units=2)  # fmt: skip
    assert r.ok and r.data["breakdown"]["rooms_paise"] == 2 * 2 * 890_000


# 5 ---------------------------------------------------------------- get_policy


@pytest.mark.parametrize(
    "prop, topic, known, text",
    [
        ("casa-azul-villas", "pets", True, "Pets are not allowed."),
        ("palm-shade-villa", "pets", True, "Small pets are allowed for a fee of ₹1,000 per stay."),
        ("haveli-rajwada", "min_stay", True,
         "Stays with a Friday or Saturday check-in need a minimum of 2 nights."),
        ("sea-breeze-cottages", "check_in_out", False, None),
        ("casa-azul-villas", "helipad", False, None),
    ],
)  # fmt: skip
async def test_policy(env, prop, topic, known, text):
    r = await call(env, "get_policy", property_id=env.props[prop], topic=topic)
    assert r.ok and r.data["known"] is known
    assert r.data.get("text") == text


# ---------------------------------------------------------------- registry


class _In(BaseModel):
    x: int = 0


async def test_registry_validation_timeout_crash_and_events(env):
    async def slow(ctx, inp):
        await asyncio.sleep(5)

    async def boom(ctx, inp):
        raise RuntimeError("secret detail")

    reg = {**TOOLS, "slow": ToolSpec("slow", _In, slow), "boom": ToolSpec("boom", _In, boom)}
    ctx = env.ctx_for(env.session_id, timeout_s=0.2)

    r = await run_tool(ctx, "search_properties", {"adults": 0})
    assert r.error.code == "VALIDATION"
    assert (await run_tool(ctx, "nope", {})).error.code == "NOT_FOUND"
    assert (await run_tool(ctx, "slow", {}, registry=reg)).error.code == "TIMEOUT"
    crashed = await run_tool(ctx, "boom", {}, registry=reg)
    assert crashed.error.code == "INTERNAL" and "secret" not in crashed.error.message

    async with env.sm() as s:
        events = (await s.scalars(select(Event).where(Event.type == "tool_call"))).all()
    assert [e.data["tool"] for e in events] == ["search_properties", "nope", "slow", "boom"]
    assert all(e.latency_ms is not None and e.session_id == env.session_id for e in events)


async def test_write_tool_timeout_does_not_cut_transaction(env):
    """A write that outlives the budget returns TIMEOUT on time but still completes."""
    finished = asyncio.Event()

    async def slow_write(ctx, inp):
        await asyncio.sleep(0.4)
        finished.set()
        return {"done": True}

    async def slow_read(ctx, inp):
        await asyncio.sleep(0.4)
        finished.set()

    reg = {
        "w": ToolSpec("w", _In, slow_write, writes=True),
        "r": ToolSpec("r", _In, slow_read),
    }
    ctx = env.ctx_for(env.session_id, timeout_s=0.1)
    assert (await run_tool(ctx, "w", {}, registry=reg)).error.code == "TIMEOUT"
    await asyncio.wait_for(finished.wait(), 2)  # the write still ran to completion
    finished.clear()
    assert (await run_tool(ctx, "r", {}, registry=reg)).error.code == "TIMEOUT"
    await asyncio.sleep(0.5)
    assert not finished.is_set()  # reads are simply cancelled
