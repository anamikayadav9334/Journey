"""Tool 2: batched availability (one query; 30 s cache per room+dates)."""

from sqlalchemy import text

from app.schemas.tools import CheckAvailabilityIn
from app.tools.base import ToolContext, ToolFailure

SQL = text(
    """
    SELECT room_type_id, count(*) AS n, min(units_total - units_held - units_booked) AS free
    FROM inventory
    WHERE room_type_id = ANY(:ids) AND date >= :ci AND date < :co
    GROUP BY room_type_id
    """
)


async def check_availability(ctx: ToolContext, inp: CheckAvailabilityIn) -> dict:
    if inp.check_in < ctx.today():
        raise ToolFailure("VALIDATION", "check_in is in the past")
    cat = await ctx.catalog.get()
    ids = list(dict.fromkeys(inp.room_type_ids))
    unknown = [i for i in ids if i not in cat.rooms]
    if unknown:
        raise ToolFailure("NOT_FOUND", f"unknown room_type_id(s): {unknown}")
    n_nights = (inp.check_out - inp.check_in).days

    found: dict[int, tuple[int, int]] = {}
    misses = []
    for rid in ids:
        hit = ctx.availability.get((rid, inp.check_in, inp.check_out))
        if hit:
            found[rid] = hit
        else:
            misses.append(rid)
    if misses:
        async with ctx.sessionmaker() as s:
            rows = (
                await s.execute(SQL, {"ids": misses, "ci": inp.check_in, "co": inp.check_out})
            ).all()
        got = {r.room_type_id: (r.n, r.free) for r in rows}
        for rid in misses:
            n, free = got.get(rid, (0, 0))
            ctx.availability.put((rid, inp.check_in, inp.check_out), n, free)
            found[rid] = (n, free)

    rooms = []
    for rid in ids:
        n, free = found[rid]
        complete = n == n_nights  # a missing inventory row = not sellable
        rooms.append(
            {
                "room_type_id": rid,
                "available": complete and free >= inp.units,
                "min_units_free": free if complete else 0,
            }
        )
    return {
        "check_in": inp.check_in.isoformat(),
        "check_out": inp.check_out.isoformat(),
        "units": inp.units,
        "rooms": rooms,
    }
