"""Tool 3: room data + applicable add-ons; unknown fields are reported as unknown."""

from app.schemas.tools import GetRoomDetailsIn
from app.tools.base import ToolContext, ToolFailure


async def get_room_details(ctx: ToolContext, inp: GetRoomDetailsIn) -> dict:
    cat = await ctx.catalog.get()
    room = cat.rooms.get(inp.room_type_id)
    if not room:
        raise ToolFailure("NOT_FOUND", f"room_type_id {inp.room_type_id} not found")
    prop = cat.properties[room.property_id]
    amenities = cat.room_amenities(room)

    fields = []
    for f in inp.fields or []:
        key = f.strip().lower()
        if key in room.unknown_fields:
            fields.append({"field": key, "known": False})
        elif key in amenities:
            fields.append({"field": key, "known": True, "value": True})
        else:
            # Not in our data either way -> unknown, never guessed (offer to check).
            fields.append({"field": key, "known": False})

    return {
        "room": {
            "room_type_id": room.id,
            "name": room.name,
            "description": room.description,
            "capacity_adults": room.capacity_adults,
            "capacity_total": room.capacity_total,
            "bedrooms": room.bedrooms,
            "beds": room.beds,
            "amenities": sorted(amenities),
            "unknown_fields": list(room.unknown_fields),
            "base_rate_paise": room.base_rate_paise,
            "photos": list(room.photos),
        },
        "property": {
            "property_id": prop.id,
            "slug": prop.slug,
            "name": prop.name,
            "region": prop.region,
            "area": prop.area,
            "tags": sorted(prop.tags),
        },
        "addons": [
            {
                "slug": a.slug,
                "name": a.name,
                "unit": a.unit,
                "price_paise": a.price_paise,
                "vehicle_capacity": a.vehicle_capacity,
                "description": a.description,
            }
            for a in cat.addons_for(room)
        ],
        "fields": fields,
    }
