"""Tool 4: price via the pure engine, persisted as a quote (valid QUOTE_TTL_MIN)."""

from datetime import timedelta

from app.core.dates import MAX_NIGHTS
from app.core.pricing import GuestCount, PricingError
from app.core.pricing import calculate_price as engine
from app.models import Quote
from app.schemas.tools import CalculatePriceIn
from app.tools.base import ToolContext, ToolFailure


async def calculate_price(ctx: ToolContext, inp: CalculatePriceIn) -> dict:
    cat = await ctx.catalog.get()
    room = cat.rooms.get(inp.room_type_id)
    if not room:
        raise ToolFailure("NOT_FOUND", f"room_type_id {inp.room_type_id} not found")
    if inp.check_in < ctx.today():
        raise ToolFailure("VALIDATION", "check_in is in the past")
    n = (inp.check_out - inp.check_in).days
    if n > MAX_NIGHTS:
        raise ToolFailure("VALIDATION", f"max {MAX_NIGHTS} nights")
    guests = GuestCount(inp.adults, tuple(inp.children_ages), inp.children)
    per_unit = -(-guests.total // inp.units)
    if per_unit > room.capacity_total or -(-inp.adults // inp.units) > room.capacity_adults:
        raise ToolFailure("VALIDATION", "capacity_exceeded")

    available = {a.slug: a for a in cat.addons_for(room)}
    unknown = [s for s in inp.addon_slugs if s not in available]
    if unknown:
        raise ToolFailure("VALIDATION", f"add-on(s) not offered for this room: {unknown}")
    addons = [available[s].as_input() for s in dict.fromkeys(inp.addon_slugs)]

    try:
        b = engine(
            base_rate_paise=room.base_rate_paise,
            rules=list(room.rules),
            check_in=inp.check_in,
            check_out=inp.check_out,
            guests=guests,
            addons=addons,
            tax_rate_pct=ctx.tax_rate_pct,
            units=inp.units,
        )
    except PricingError as e:
        raise ToolFailure("VALIDATION", str(e)) from e

    prop = cat.properties[room.property_id]
    breakdown = {
        **b.to_dict(),
        "property_id": prop.id,
        "property_name": prop.name,
        "room_type_id": room.id,
        "room_name": room.name,
        "check_in": inp.check_in.isoformat(),
        "check_out": inp.check_out.isoformat(),
        "n_nights": n,
        "tax_label": f"Taxes (demo rate {b.tax_rate_pct}%)",
    }
    valid_until = ctx.now() + timedelta(minutes=ctx.quote_ttl_min)
    guests_json = {
        "adults": inp.adults,
        "children": guests.n_children,
        "children_ages": inp.children_ages,
    }
    async with ctx.sessionmaker() as s, s.begin():
        q = Quote(
            session_id=inp.session_id,
            room_type_id=room.id,
            check_in=inp.check_in,
            check_out=inp.check_out,
            guests=guests_json,
            addons=[a.slug for a in addons],
            breakdown=breakdown,
            total_paise=b.total_paise,
            valid_until=valid_until,
        )
        s.add(q)
        await s.flush()
        quote_id = str(q.id)
    return {
        "quote_id": quote_id,
        "total_paise": b.total_paise,
        "breakdown": breakdown,
        "valid_until": valid_until.isoformat(),
    }
