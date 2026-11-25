"""Tool 1: hard filters only (region/area, capacity, required amenities). No availability."""

from math import ceil

from app.core.dates import nights
from app.core.pricing import nightly_rate
from app.schemas.tools import SearchPropertiesIn
from app.tools.base import ToolContext, ToolFailure


async def search_properties(ctx: ToolContext, inp: SearchPropertiesIn) -> dict:
    if inp.check_in and inp.check_out and inp.check_out <= inp.check_in:
        raise ToolFailure("VALIDATION", "check_out must be after check_in")
    cat = await ctx.catalog.get()
    guests = inp.adults + inp.children
    per_unit, per_unit_adults = ceil(guests / inp.units), ceil(inp.adults / inp.units)
    required = {a.lower() for a in inp.amenities_required}
    out = []
    for room in cat.rooms.values():
        prop = cat.properties[room.property_id]
        if inp.region and prop.region.lower() != inp.region.lower():
            continue
        if inp.area and prop.area.lower() != inp.area.lower():
            continue
        if per_unit > room.capacity_total or per_unit_adults > room.capacity_adults:
            continue
        amenities = cat.room_amenities(room)
        if not required <= amenities:
            continue
        if inp.check_in and inp.check_out:
            rates = [nightly_rate(room.base_rate_paise, list(room.rules), d)[0]
                     for d in nights(inp.check_in, inp.check_out)]  # fmt: skip
            nightly = round(sum(rates) / len(rates) / 100) * 100
        else:
            nightly = room.base_rate_paise
        out.append(
            {
                "property_id": prop.id,
                "property_name": prop.name,
                "region": prop.region,
                "area": prop.area,
                "city": prop.city,
                "room_type_id": room.id,
                "room_name": room.name,
                "capacity_adults": room.capacity_adults,
                "capacity_total": room.capacity_total,
                "bedrooms": room.bedrooms,
                "amenities": sorted(amenities),
                "tags": sorted(prop.tags),
                "base_rate_paise": room.base_rate_paise,
                "nightly_paise": nightly,
                "within_budget": inp.budget_max_paise is None
                or nightly * inp.units <= inp.budget_max_paise,
            }
        )
    out.sort(key=lambda c: (c["nightly_paise"], c["room_type_id"]))
    return {"candidates": out, "count": len(out)}
