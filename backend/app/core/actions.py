"""Executes a Plan with tools (7.2 #5) and builds FACTS + cards. Code decides (D1).

Every number a guest will see comes from a tool result placed into FACTS here.
"""

import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from math import ceil
from typing import Any

from app.core.dates import IST, format_range
from app.core.facts import Facts, inr, words
from app.core.planner import Plan
from app.core.pricing import round_rupee
from app.core.ranking import Candidate, Criteria, Ranked, rank, relaxation_steps
from app.schemas.tools import ToolResult
from app.schemas.trip import HoldRef, PresentedOption, QuoteRef, TripState
from app.services.catalog import Catalog
from app.services.handoff import build_summary
from app.tools.base import ToolContext
from app.tools.registry import run_tool

MAX_OPTIONS = 2
DATE_CHIPS = ["This weekend", "Next weekend", "Pick exact dates"]
GUEST_CHIPS = ["2 adults", "4 adults", "2 adults + 2 kids"]


@dataclass
class ExecCtx:
    tools: ToolContext
    catalog: Catalog
    state: TripState
    today: date
    now: datetime
    facts: Facts = field(default_factory=Facts)
    cards: list[dict] = field(default_factory=list)
    chips: list[str] = field(default_factory=list)
    tool_log: list[dict] = field(default_factory=list)
    reply_hint: str | None = None  # template key the fallback should use
    handoff: dict | None = None  # set when tool 8 opened a handoff this turn

    @property
    def session_id(self):
        return self.tools.session_id


def avg_per_night(rooms_paise: int, n_nights: int) -> int:
    """Average nightly room price, rounded half-up to a whole rupee (displayable)."""
    return round_rupee(Decimal(rooms_paise) / max(1, n_nights))


# ---------------------------------------------------------------- tool helper


async def tool(ctx: ExecCtx, name: str, **inp: Any) -> ToolResult:
    started = time.perf_counter()
    r = await run_tool(ctx.tools, name, inp)
    ctx.tool_log.append(
        {
            "tool": name,
            "ok": r.ok,
            "ms": int((time.perf_counter() - started) * 1000),
            "error": r.error.code if r.error else None,
        }
    )
    return r


# ---------------------------------------------------------------- criteria + search


def criteria(state: TripState, catalog: Catalog) -> Criteria:
    region, area = state.destination.region, state.destination.area
    city = None
    for p in catalog.properties.values():
        if (region and p.region.lower() == region.lower()) or (
            area and p.area.lower() == area.lower()
        ):
            city = p.city
            region = region or p.region
            break
    g = state.guests
    return Criteria(
        region=region,
        area=area,
        city=city,
        adults=g.adults or 1,
        children=max(g.children, len(g.children_ages)),
        amenities_required=frozenset(state.amenities_required),
        amenities_nice=frozenset(state.amenities_nice),
        room_prefs=frozenset(state.room_prefs),
        budget_max_paise=state.budget.max_per_night_paise,
    )


def _min_stay_violation(ctx: ExecCtx, property_id: int, ci: date, co: date) -> int | None:
    n = (co - ci).days
    for rule in ctx.catalog.properties[property_id].min_stay:
        if ci.weekday() in rule.checkin_weekdays and n < rule.min_nights:
            return rule.min_nights
    return None


async def _ranked(
    ctx: ExecCtx, crit: Criteria, ci: date, co: date, *, max_nightly: int | None = None
) -> tuple[list[Ranked], list[dict]]:
    """search -> min-stay filter -> batched availability -> rank. Returns (ranked, blocked)."""
    inp: dict[str, Any] = {
        "adults": crit.adults,
        "children": crit.children,
        "amenities_required": sorted(crit.amenities_required),
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "units": crit.units,
    }
    if crit.area:
        inp["area"] = crit.area
    elif crit.region:
        inp["region"] = crit.region
    r = await tool(ctx, "search_properties", **inp)
    if not r.ok:
        return [], []
    cands = r.data["candidates"]
    if not (crit.region or crit.area) and crit.city:
        cands = [c for c in cands if c["city"].lower() == crit.city.lower()]
    if crit.property_id is not None:
        cands = [c for c in cands if c["property_id"] == crit.property_id]
    cands = [c for c in cands if c["room_type_id"] not in crit.exclude_room_type_ids]
    if max_nightly is not None:
        cands = [c for c in cands if c["nightly_paise"] < max_nightly]

    blocked, ok = [], []
    for c in cands:
        need = _min_stay_violation(ctx, c["property_id"], ci, co)
        if need:
            blocked.append({"property": c["property_name"], "min_nights": need})
        else:
            ok.append(c)
    if not ok:
        return [], blocked

    av = await tool(
        ctx,
        "check_availability",
        room_type_ids=[c["room_type_id"] for c in ok][:50],
        check_in=ci.isoformat(),
        check_out=co.isoformat(),
        units=crit.units,
    )
    avail = {x["room_type_id"]: x for x in av.data["rooms"]} if av.ok else {}
    candidates = [
        Candidate(
            property_id=c["property_id"],
            property_name=c["property_name"],
            region=c["region"],
            area=c["area"],
            city=c["city"],
            room_type_id=c["room_type_id"],
            room_name=c["room_name"],
            capacity_adults=c["capacity_adults"],
            capacity_total=c["capacity_total"],
            bedrooms=c["bedrooms"],
            amenities=frozenset(c["amenities"]),
            tags=frozenset(c["tags"]),
            nightly_paise=c["nightly_paise"] * crit.units,
            available=avail.get(c["room_type_id"], {}).get("available", False),
            units_free=avail.get(c["room_type_id"], {}).get("min_units_free"),
        )
        for c in ok
    ]
    ctx.facts.add(
        "availability_checked",
        check_in=ci.isoformat(),
        check_out=co.isoformat(),
        rooms=[
            {"room": c.room_name, "property": c.property_name, "available": c.available}
            for c in candidates
        ],
    )
    # dedupe distinct blocked properties
    blocked = list({b["property"]: b for b in blocked}.values())
    return rank(candidates, crit), blocked


async def find_options(
    ctx: ExecCtx, crit: Criteria, ci: date, co: date, *, max_nightly: int | None = None
) -> tuple[list[Ranked], dict | None, date, date]:
    """Ranked options, relaxing ONE constraint at a time (7.5) until something fits."""
    ranked, blocked = await _ranked(ctx, crit, ci, co, max_nightly=max_nightly)
    for b in blocked:
        ctx.facts.add(
            "min_stay",
            property=b["property"],
            min_nights=b["min_nights"],
            requested_nights=(co - ci).days,
        )
    if ranked:
        return ranked, None, ci, co
    steps = relaxation_steps(crit, ci, co, today=ctx.today, selected_property=0)
    for step in steps:
        if step.name == "other_room_type":
            continue  # only meaningful for a selected room (reprice path)
        sc = step.criteria
        if step.name == "split_rooms":
            sc = replace(sc, property_id=None)  # two units of one room type, any property
        r, _ = await _ranked(ctx, sc, step.check_in, step.check_out, max_nightly=max_nightly)
        if r:
            for x in r:
                x.relaxed.append(step.label)
            relax = {"step": step.name, "label": step.label, "units": sc.units}
            return r, relax, step.check_in, step.check_out
    return [], None, ci, co


# ---------------------------------------------------------------- pricing + presenting


async def quote_room(
    ctx: ExecCtx,
    room_type_id: int,
    ci: date,
    co: date,
    units: int = 1,
    addon_slugs: list[str] | None = None,
) -> dict | None:
    g = ctx.state.guests
    if addon_slugs is None:  # the guest's chosen add-ons, if this room offers them
        offered = {a.slug for a in ctx.catalog.addons_for(ctx.catalog.rooms[room_type_id])}
        addon_slugs = [a for a in ctx.state.addons if a in offered]
    r = await tool(
        ctx,
        "calculate_price",
        session_id=str(ctx.session_id),
        room_type_id=room_type_id,
        check_in=ci.isoformat(),
        check_out=co.isoformat(),
        adults=g.adults or 1,
        children=max(g.children, len(g.children_ages)),
        children_ages=g.children_ages,
        units=units,
        addon_slugs=addon_slugs or [],
    )
    return r.data if r.ok else None


def price_fact_data(q: dict) -> dict:
    b = q["breakdown"]
    return {
        "property": b["property_name"],
        "room": b["room_name"],
        "dates": format_range(
            date.fromisoformat(b["check_in"]), date.fromisoformat(b["check_out"])
        ),
        "nights": b["n_nights"],
        "units": b["units"],
        "rooms_total": inr(b["rooms_paise"]),
        "addons": [{"name": a["name"], "amount": inr(a["amount_paise"])} for a in b["addons"]],
        "tax_label": b["tax_label"],
        "tax": inr(b["tax_paise"]),
        "total": inr(b["total_paise"]),
        "total_paise": b["total_paise"],
        "nightly_rates": sorted({inr(n["rate_paise"]) for n in b["nights"]}),
    }


def _card(ctx: ExecCtx, q: dict, match: str, kind: str = "property") -> dict:
    b = q["breakdown"]
    prop = ctx.catalog.properties[b["property_id"]]
    return {
        "kind": kind,
        "property_id": prop.id,
        "room_type_id": b["room_type_id"],
        "title": f"{prop.name} · {b['room_name']}",
        "subtitle": f"{prop.area}, {prop.region}",
        "photo_url": (ctx.catalog.rooms[b["room_type_id"]].photos or (prop.hero_photo,))[0],
        "match": match,
        "breakdown": b,
        "total_paise": b["total_paise"],
        "actions": [
            {
                "label": "Hold for 24 hours",
                "action": "hold",
                "payload": {"quote_id": q["quote_id"]},
            },
            {
                "label": "View property",
                "action": "link",
                "payload": {"href": f"/property/{prop.slug}"},
            },
        ],
        "link": f"/property/{prop.slug}",
    }


def _set_quote(ctx: ExecCtx, q: dict) -> None:
    b = q["breakdown"]
    s = ctx.state
    s.selected.property_id = b["property_id"]
    s.selected.room_type_id = b["room_type_id"]
    s.quote = QuoteRef(
        quote_id=q["quote_id"],
        total_paise=q["total_paise"],
        breakdown=b,
        valid_until=datetime.fromisoformat(q["valid_until"]),
    )


async def present(
    ctx: ExecCtx, ranked: list[Ranked], relax: dict | None, ci: date, co: date
) -> None:
    units = relax["units"] if relax else 1
    if relax:
        ctx.facts.add(
            "relaxation",
            changed=relax["label"],
            new_dates=format_range(ci, co) if relax["step"] == "dates_shift" else None,
        )
        if relax["step"] == "dates_shift":
            ctx.state.check_in, ctx.state.check_out = ci, co
            ctx.state.nights = (co - ci).days
            ctx.state.dates_confirmed = False
    options: list[PresentedOption] = []
    for i, r in enumerate(ranked[:MAX_OPTIONS], start=1):
        c = r.candidate
        q = await quote_room(ctx, c.room_type_id, ci, co, units=units)
        if not q:
            continue
        details = ctx.catalog.rooms[c.room_type_id]
        ctx.facts.add(
            "option",
            rank=i,
            **price_fact_data(q),
            area=c.area,
            region=c.region,
            sleeps=details.capacity_total,
            bedrooms=details.bedrooms,
            amenities=[words(a) for a in sorted(c.amenities)],
            per_night_avg=inr(
                avg_per_night(q["breakdown"]["rooms_paise"], q["breakdown"]["n_nights"])
            ),
            over_budget=r.over_budget,
            score=r.score,
        )
        options.append(
            PresentedOption(
                rank=i,
                property_id=c.property_id,
                room_type_id=c.room_type_id,
                label=f"{c.property_name} – {c.room_name}",
            )
        )
        ctx.cards.append(_card(ctx, q, "recommended"))
        if i == 1:
            _set_quote(ctx, q)
    ctx.state.last_presented_options = options
    if options:
        ctx.state.stage = "recommend"
        ctx.chips = (
            ["Hold the first one", "Tell me about the second"]
            if len(options) > 1
            else ["Hold for 24 hours", "Any cheaper option?"]
        )
        ctx.reply_hint = "recommend"


# ---------------------------------------------------------------- action handlers


async def act_recommend(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    crit = criteria(s, ctx.catalog)
    ranked, relax, ci, co = await find_options(ctx, crit, s.check_in, s.check_out)
    if not ranked:
        ctx.facts.add(
            "no_match",
            destination=s.destination.area or s.destination.region,
            must_have=[words(a) for a in s.amenities_required],
            guests=crit.guests,
            dates=format_range(s.check_in, s.check_out),
        )
        alt = await _suggest_elsewhere(ctx, crit)
        ctx.reply_hint = "no_match"
        ctx.chips = alt or ["Change dates", "Change destination"]
        return
    await present(ctx, ranked, relax, ci, co)


async def _suggest_elsewhere(ctx: ExecCtx, crit: Criteria) -> list[str]:
    """No match even after relaxing: say which other regions have rooms that fit."""
    regions = []
    for p in ctx.catalog.properties.values():
        if p.region in (crit.region,) or p.region in regions:
            continue
        for rid in p.room_ids:
            room = ctx.catalog.rooms[rid]
            amen = ctx.catalog.room_amenities(room)
            if crit.amenities_required <= amen and room.capacity_total >= crit.guests:
                regions.append(p.region)
                break
    if regions:
        ctx.facts.add("elsewhere", regions_with_match=regions)
        return [f"Show {r}" for r in regions[:3]]
    return []


async def act_reprice(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    rid = s.selected.room_type_id
    room = ctx.catalog.rooms[rid]
    g = s.guests
    total = (g.adults or 1) + max(g.children, len(g.children_ages))
    if total > room.capacity_total or (g.adults or 1) > room.capacity_adults:
        await act_explain_capacity(ctx, plan)
        return
    need = _min_stay_violation(ctx, room.property_id, s.check_in, s.check_out)
    if need:
        # Eval 18: a named room must respect the property's minimum stay (no 1-night quote)
        s.quote = None
        ctx.facts.add(
            "min_stay",
            property=ctx.catalog.properties[room.property_id].name,
            min_nights=need,
            requested_nights=(s.check_out - s.check_in).days,
        )
        ctx.facts.add("no_match", destination=ctx.catalog.properties[room.property_id].name)
        ctx.chips = [f"Make it {need} nights", "Change dates"]
        ctx.reply_hint = "no_match"
        return
    av = await tool(
        ctx,
        "check_availability",
        room_type_ids=[rid],
        check_in=s.check_in.isoformat(),
        check_out=s.check_out.isoformat(),
    )
    if av.ok and av.data["rooms"][0]["available"]:
        q = await quote_room(ctx, rid, s.check_in, s.check_out)
        if q:
            _set_quote(ctx, q)
            ctx.facts.add(
                "availability_checked",
                check_in=s.check_in.isoformat(),
                check_out=s.check_out.isoformat(),
                rooms=[{"room": room.name, "available": True}],
            )
            ctx.facts.add(
                "quote",
                **price_fact_data(q),
                why_best=plan.params.get("why_best", False),
                sleeps=room.capacity_total,
                amenities=[words(a) for a in sorted(ctx.catalog.room_amenities(room))],
            )
            ctx.cards.append(_card(ctx, q, "recommended", kind="price"))
            s.stage = "quote"
            ctx.chips = ["Hold for 24 hours", "Any cheaper option?", "Add breakfast"]
            ctx.reply_hint = "quote"
            return
    # Not available on these dates: relax around this room (dates, then other rooms there)
    ctx.facts.add(
        "availability_checked",
        check_in=s.check_in.isoformat(),
        check_out=s.check_out.isoformat(),
        rooms=[{"room": room.name, "available": False}],
    )
    crit = replace(criteria(s, ctx.catalog), property_id=room.property_id)
    ranked, relax, ci, co = await find_options(
        ctx, replace(crit, region=None, area=None, city=None), s.check_in, s.check_out
    )
    ranked = [r for r in ranked if r.candidate.room_type_id != rid] or ranked
    if not ranked:
        ranked, relax, ci, co = await find_options(
            ctx, criteria(s, ctx.catalog), s.check_in, s.check_out
        )
    ctx.facts.add(
        "sold_out",
        room=room.name,
        property=ctx.catalog.properties[room.property_id].name,
        dates=format_range(s.check_in, s.check_out),
    )
    if ranked:
        if relax is None:
            relax = {"step": "other_room_type", "label": "a different room", "units": 1}
        await present(ctx, ranked, relax, ci, co)
        ctx.reply_hint = "sold_out_alternative"
    else:
        ctx.reply_hint = "no_match"


async def act_select_option(ctx: ExecCtx, plan: Plan) -> None:
    rid = plan.params["room_type_id"]
    ctx.state.selected.room_type_id = rid
    ctx.state.selected.property_id = ctx.catalog.rooms[rid].property_id
    ctx.state.quote = None
    await act_reprice(ctx, plan)


async def act_explain_capacity(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    room = ctx.catalog.rooms[s.selected.room_type_id]
    prop = ctx.catalog.properties[room.property_id]
    g = s.guests
    total = (g.adults or 1) + max(g.children, len(g.children_ages))
    ctx.facts.add(
        "capacity_issue",
        room=room.name,
        property=prop.name,
        sleeps=room.capacity_total,
        guests=total,
    )
    ci, co = s.check_in, s.check_out
    chips = []
    # a) a bigger room at the same property
    crit = replace(criteria(s, ctx.catalog), property_id=prop.id, region=None, area=None, city=None)
    ranked, _ = await _ranked(ctx, crit, ci, co)
    if ranked:
        q = await quote_room(ctx, ranked[0].candidate.room_type_id, ci, co)
        if q:
            ctx.facts.add(
                "alternative",
                kind="bigger_room",
                **price_fact_data(q),
                sleeps=ranked[0].candidate.capacity_total,
            )
            ctx.cards.append(_card(ctx, q, "recommended"))
            chips.append(f"Book the {q['breakdown']['room_name']}")
    # b) two units of the same room
    per_unit = ceil(total / 2)
    if per_unit <= room.capacity_total:
        av = await tool(
            ctx,
            "check_availability",
            room_type_ids=[room.id],
            check_in=ci.isoformat(),
            check_out=co.isoformat(),
            units=2,
        )
        if av.ok and av.data["rooms"][0]["available"]:
            q = await quote_room(ctx, room.id, ci, co, units=2)
            if q:
                ctx.facts.add("alternative", kind="two_rooms", **price_fact_data(q))
                chips.append(f"Two {room.name}s")
    s.quote = None
    ctx.chips = chips + ["Change guests"]
    ctx.reply_hint = "capacity"


async def act_cheaper(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    current = None
    if s.quote:
        b = s.quote.breakdown
        current = avg_per_night(b["rooms_paise"], b["n_nights"])
    crit = criteria(s, ctx.catalog)
    if current is None:
        await act_recommend(ctx, plan)
        return
    ranked, relax, ci, co = await find_options(
        ctx, replace(crit, budget_max_paise=None), s.check_in, s.check_out, max_nightly=current
    )
    if not ranked:
        ctx.facts.add("no_cheaper", current_per_night=inr(current))
        ctx.chips = ["Keep this one", "Change dates"]
        ctx.reply_hint = "no_cheaper"
        return
    ranked.sort(key=lambda r: r.candidate.nightly_paise)
    await present(ctx, ranked, relax, ci, co)


async def act_create_hold(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    qid = plan.params["quote_id"]
    r = await tool(
        ctx,
        "create_booking_hold",
        session_id=str(ctx.session_id),
        quote_id=qid,
        idempotency_key=f"{ctx.session_id}:{qid}",
    )
    if not r.ok:
        ctx.facts.add("hold_failed", reason=r.error.code)
        ctx.reply_hint = "hold_failed"
        ctx.chips = ["Show other options"]
        return
    h = r.data
    expires = datetime.fromisoformat(h["expires_at"])
    s.hold = HoldRef(hold_id=h["hold_id"], status=h["status"], expires_at=expires)
    s.stage = "hold"
    ctx.facts.add(
        "hold",
        total=inr(s.quote.total_paise),
        hold_hours=ctx.tools.hold_ttl_hours,
        expires=expires.astimezone(IST).strftime("%a %-d %b, %-I:%M %p IST"),
        checkout_link=f"/checkout/{h['hold_id']}",
    )
    ctx.cards.append(
        {
            "kind": "hold",
            "property_id": s.selected.property_id,
            "room_type_id": s.selected.room_type_id,
            "title": "Held for 24 hours",
            "subtitle": expires.astimezone(IST).strftime("until %a %-d %b, %-I:%M %p"),
            "photo_url": None,
            "match": "recommended",
            "total_paise": s.quote.total_paise,
            "actions": [
                {
                    "label": "Pay now (demo)",
                    "action": "link",
                    "payload": {"href": f"/checkout/{h['hold_id']}"},
                }
            ],
            "link": f"/checkout/{h['hold_id']}",
        }
    )
    ctx.chips = ["Pay now (demo)", "Add airport pickup"]
    ctx.reply_hint = "hold"


async def act_answer_policy(ctx: ExecCtx, plan: Plan) -> None:
    topic = plan.params["topic"]
    for pid in plan.params["property_ids"]:
        r = await tool(ctx, "get_policy", property_id=pid, topic=topic)
        prop = ctx.catalog.properties[pid].name
        if r.ok:
            ctx.facts.add(
                "policy", property=prop, topic=topic, known=r.data["known"], text=r.data.get("text")
            )
    ctx.chips = (
        ["Check with the property"]
        if any(not f["known"] for f in ctx.facts.of_type("policy"))
        else []
    )
    ctx.reply_hint = "policy"


async def act_answer_detail(ctx: ExecCtx, plan: Plan) -> None:
    rid, fld = plan.params["room_type_id"], plan.params["field"]
    r = await tool(ctx, "get_room_details", room_type_id=rid, fields=[fld])
    if r.ok:
        d = r.data
        f = d["fields"][0]
        ctx.facts.add(
            "room_detail",
            property=d["property"]["name"],
            room=d["room"]["name"],
            field=words(f["field"]),
            known=f["known"],
            value=f.get("value"),
            sleeps=d["room"]["capacity_total"],
            beds=d["room"]["beds"],
            amenities=[words(a) for a in d["room"]["amenities"]],
        )
        if not f["known"]:
            ctx.chips = ["Yes, please check", "No problem"]
    ctx.reply_hint = "detail"


async def act_ask_slot(ctx: ExecCtx, plan: Plan) -> None:
    slot = plan.ask_slot
    if slot == "destination":
        chips = sorted({p.region for p in ctx.catalog.properties.values()})[:4]
    elif slot == "dates":
        chips = DATE_CHIPS
    else:
        chips = GUEST_CHIPS
    ctx.facts.add(
        "ask",
        slot=slot,
        greet=plan.params.get("greet", False),
        off_topic=plan.params.get("off_topic", False),
        options=chips,
    )
    ctx.chips = chips
    ctx.reply_hint = "ask_slot"


async def act_explain_issue(ctx: ExecCtx, plan: Plan) -> None:
    for code in plan.params["codes"]:
        ctx.facts.add("issue", code=code)
    ctx.chips = DATE_CHIPS if any("date" in c for c in plan.params["codes"]) else []
    ctx.reply_hint = "issue"


async def act_present_quote(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    if plan.params.get("no_discount"):
        ctx.facts.add("no_discount", note="Prices are fixed. No discounts or offers apply.")
    q = {
        "quote_id": s.quote.quote_id,
        "total_paise": s.quote.total_paise,
        "breakdown": s.quote.breakdown,
    }
    ctx.facts.add("quote", **price_fact_data(q))
    ctx.chips = ["Hold for 24 hours", "Any cheaper option?"]
    ctx.reply_hint = "quote"


async def act_no_discount(ctx: ExecCtx, plan: Plan) -> None:
    ctx.facts.add("no_discount", note="Prices are fixed. No discounts or offers apply.")
    ctx.reply_hint = "no_discount"


async def act_simple(ctx: ExecCtx, plan: Plan) -> None:
    s = ctx.state
    if plan.next_action == "pay_link" and s.hold:
        ctx.facts.add(
            "hold",
            checkout_link=f"/checkout/{s.hold.hold_id}",
            expires=s.hold.expires_at.astimezone(IST).strftime("%a %-d %b, %-I:%M %p IST"),
        )
        ctx.chips = ["Pay now (demo)"]
    elif plan.next_action == "escalate":
        reason = plan.params.get("reason") or "asked_for_human"
        r = await tool(
            ctx,
            "escalate_to_human",
            session_id=ctx.session_id,
            reason=reason,
            summary=build_summary(s, ctx.catalog, reason),
        )
        if r.ok:
            ctx.handoff = r.data
        ctx.facts.add("handoff", reason=reason, opened=r.ok)
    elif plan.next_action == "ask_which_option":
        ctx.facts.add("which_option", options=[o.label for o in s.last_presented_options])
        ctx.chips = [o.label for o in s.last_presented_options][:4]
    elif plan.next_action == "ask_which_property":
        ctx.facts.add("which_property", topic=plan.params.get("topic"))
        ctx.chips = [p.name for p in ctx.catalog.properties.values()][:4]
    elif plan.next_action == "hold_exists" and s.hold:
        ctx.facts.add(
            "hold",
            checkout_link=f"/checkout/{s.hold.hold_id}",
            expires=s.hold.expires_at.astimezone(IST).strftime("%a %-d %b, %-I:%M %p IST"),
        )
    ctx.facts.add("next_step", action=plan.next_action)
    ctx.reply_hint = plan.next_action


def _property_card(ctx: ExecCtx, pid: int, match: str) -> dict:
    p = ctx.catalog.properties[pid]
    return {
        "kind": "property",
        "property_id": p.id,
        "room_type_id": None,
        "title": p.name,
        "subtitle": f"{p.area}, {p.region}",
        "photo_url": p.hero_photo,
        "match": match,
        "actions": [],
        "link": f"/property/{p.slug}",
    }


async def act_identify_image(ctx: ExecCtx, plan: Plan) -> None:
    """Tool 7 + what to show: exact -> that property (priced if we know enough);
    similar -> up to 3 lookalikes, clearly labelled; none -> ask what they want."""
    from app.core.state import _derive

    s = ctx.state
    r = await tool(
        ctx,
        "identify_property_from_image",
        session_id=str(ctx.session_id),
        image_id=plan.params["image_id"],
    )
    d = r.data if r.ok else {"match": "none", "reason": "error", "candidates": []}
    if d["match"] == "exact":
        p = ctx.catalog.properties[d["property_id"]]
        ctx.facts.add(
            "image_match",
            match="exact",
            property=p.name,
            area=p.area,
            region=p.region,
            sign_text=d.get("ocr_text"),
            tags=[words(t) for t in p.tags],
        )
        s.destination.region, s.destination.area = p.region, p.area
        _derive(s)
        if not s.missing:
            crit = replace(
                criteria(s, ctx.catalog), property_id=p.id, region=None, area=None, city=None
            )
            ranked, relax, ci, co = await find_options(ctx, crit, s.check_in, s.check_out)
            if ranked:
                await present(ctx, ranked, relax, ci, co)
                for c in ctx.cards:
                    c["match"] = "exact"
                ctx.reply_hint = "image_exact_priced"
                return
        ctx.cards.append(_property_card(ctx, p.id, "exact"))
        if s.missing:
            await act_ask_slot(ctx, Plan("ask_slot", "image", ask_slot=s.missing[0]))
        ctx.reply_hint = "image_exact"
    elif d["match"] == "similar":
        cands = d["candidates"]
        ctx.facts.add(
            "image_match",
            match="similar",
            similar=[
                {
                    "property": c["property_name"],
                    "region": c["region"],
                    "in_common": [words(t) for t in c["shared_tags"]],
                }
                for c in cands
            ],
        )
        for c in cands:
            ctx.cards.append(_property_card(ctx, c["property_id"], "similar"))
        ctx.chips = [f"Tell me about {c['property_name']}" for c in cands][:3]
        ctx.reply_hint = "image_similar"
    else:
        ctx.facts.add("image_match", match="none", reason=d.get("reason"))
        ctx.chips = sorted({p.region for p in ctx.catalog.properties.values()})[:4]
        ctx.reply_hint = "image_none"


HANDLERS = {
    "identify_image": act_identify_image,
    "recommend": act_recommend,
    "reprice": act_reprice,
    "select_option": act_select_option,
    "explain_capacity": act_explain_capacity,
    "cheaper": act_cheaper,
    "create_hold": act_create_hold,
    "answer_policy": act_answer_policy,
    "answer_detail": act_answer_detail,
    "ask_slot": act_ask_slot,
    "explain_issue": act_explain_issue,
    "present_quote": act_present_quote,
    "no_discount": act_no_discount,
}


async def execute(ctx: ExecCtx, plan: Plan) -> None:
    from app.core.facts import trip_fact

    ctx.facts.add("trip", **trip_fact(ctx.state))
    handler = HANDLERS.get(plan.next_action, act_simple)
    await handler(ctx, plan)
    # the trip fact is refreshed if an action changed dates (e.g. a ±1 day relaxation)
    ctx.facts.items[0].update(trip_fact(ctx.state))
    ctx.facts.items[0]["id"] = "F1"
