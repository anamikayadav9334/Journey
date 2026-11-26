"""Public REST API (prefix /api, section 18)."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app import db
from app.api.errors import ApiError
from app.api.state import AppState, get_state
from app.core.dates import next_weekend, nights, today_ist
from app.core.money import format_inr
from app.core.pricing import nightly_rate
from app.models import Booking, Hold, Message, Quote, TripStateRow
from app.models import Session as SessionRow
from app.schemas.trip import TripState
from app.services.audit import record_event
from app.services.holds import pay_hold
from app.services.images import MAX_BYTES, save_upload
from app.services.sessions import DEMO_GUEST_NAME, DEMO_GUEST_PHONE
from app.tools.base import ToolContext, ToolFailure
from app.tools.registry import run_tool

router = APIRouter()


@router.get("/health")
async def health(request: Request) -> dict[str, str]:
    st = getattr(request.app.state, "journey", None)
    if st is None:
        return {"status": "ok", "db": await db.check_db()}
    try:
        await st.services.catalog.get()
        async with st.services.sm() as s:
            await s.execute(select(1))
        return {"status": "ok", "db": "ok"}
    except Exception:
        return {"status": "ok", "db": "error"}


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")  # Render sits behind a proxy
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------- sessions


@router.post("/sessions", status_code=201)
async def create_session(request: Request, st: AppState = Depends(get_state)) -> dict:
    row = await st.guard.create(
        ip=client_ip(request), user_agent=request.headers.get("user-agent"), now=st.services.clock()
    )
    await st.registry.to_admins(
        {"type": "session_updated", "session_id": str(row.id), "status": "active"}
    )
    return {
        "session_id": str(row.id),
        "demo_guest": {"name": DEMO_GUEST_NAME, "phone": DEMO_GUEST_PHONE},
    }


@router.get("/sessions/{session_id}")
async def get_session(session_id: uuid.UUID, st: AppState = Depends(get_state)) -> dict:
    async with st.services.sm() as s:
        row = await s.get(SessionRow, session_id)
        if row is None:
            raise ApiError("NOT_FOUND", "Chat session not found.")
        ts = await s.get(TripStateRow, session_id)
        msgs = (
            await s.scalars(
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.created_at, Message.id)
            )
        ).all()
    state = TripState.model_validate(ts.state) if ts else TripState()
    return {
        "session_id": str(row.id),
        "mode": row.mode,
        "staff_name": st.services.settings.staff_name if row.mode == "human" else None,
        "status": row.status,
        "state": state.model_dump(mode="json"),
        "messages": [
            {
                "role": m.role,
                "text": m.text,
                "turn_id": str(m.turn_id) if m.turn_id else None,
                "payload": m.payload,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }


@router.post("/sessions/{session_id}/ads/{ad_id}/click", status_code=204)
async def ad_clicked(session_id: uuid.UUID, ad_id: int, st: AppState = Depends(get_state)):
    """Section 16: log a sponsored-card click (ad_clicked with rule_id). Nothing else."""
    async with st.services.sm() as s:
        if await s.get(SessionRow, session_id) is None:
            raise ApiError("NOT_FOUND", "Chat session not found.")
    ad = next((a for a in (await st.services.catalog.get()).ads if a.id == ad_id), None)
    if ad is None:
        raise ApiError("NOT_FOUND", "Ad not found.")
    await record_event(
        st.services.sm,
        type="ad_clicked",
        actor="guest",
        session_id=session_id,
        data={"ad_id": ad.id, "slug": ad.slug, "rule_id": ad.slug},
    )
    return Response(status_code=204)


@router.post("/sessions/{session_id}/images", status_code=201)
async def upload_image(
    session_id: uuid.UUID, request: Request, st: AppState = Depends(get_state)
) -> dict:
    """Raw image bytes in the body (Content-Type image/jpeg|png|webp). Re-encoded, EXIF dropped."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        raise ApiError("VALIDATION", "Photos can be up to 4 MB.")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BYTES:
            raise ApiError("VALIDATION", "Photos can be up to 4 MB.")
    if not raw:
        raise ApiError("VALIDATION", "No photo received.")
    return await save_upload(st.services.sm, session_id, bytes(raw))


# ---------------------------------------------------------------- properties


@router.get("/properties")
async def list_properties(st: AppState = Depends(get_state)) -> dict:
    cat = await st.services.catalog.get()
    out = []
    for p in sorted(cat.properties.values(), key=lambda p: p.id):
        rates = [cat.rooms[r].base_rate_paise for r in p.room_ids]
        out.append(
            {
                "slug": p.slug,
                "name": p.name,
                "region": p.region,
                "area": p.area,
                "tags": sorted(p.tags),
                "hero_photo": p.hero_photo,
                "from_price_paise": min(rates) if rates else None,
                "rooms": len(p.room_ids),
            }
        )
    return {"properties": out}


def _tool_ctx(st: AppState) -> ToolContext:
    s = st.services
    return ToolContext(
        sessionmaker=s.sm,
        catalog=s.catalog,
        availability=s.availability,
        tax_rate_pct=s.settings.tax_rate_pct,
        timeout_s=s.settings.tool_timeout_s,
        clock=s.clock,
    )


@router.get("/properties/{slug}")
async def property_detail(
    slug: str,
    check_in: date | None = None,
    check_out: date | None = None,
    guests: int = Query(2, ge=1, le=12),
    st: AppState = Depends(get_state),
) -> dict:
    cat = await st.services.catalog.get()
    prop = next((p for p in cat.properties.values() if p.slug == slug), None)
    if prop is None:
        raise ApiError("NOT_FOUND", "Property not found.")
    if not (check_in and check_out):
        check_in, check_out = next_weekend(today_ist(st.services.clock()))  # default view
    if check_out <= check_in or check_in < today_ist(st.services.clock()):
        raise ApiError("VALIDATION", "Please choose future dates with check-out after check-in.")
    av = await run_tool(
        _tool_ctx(st),
        "check_availability",
        {
            "room_type_ids": prop.room_ids,
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
        },
    )
    avail = {x["room_type_id"]: x for x in av.data["rooms"]} if av.ok else {}
    rooms = []
    for rid in prop.room_ids:
        r = cat.rooms[rid]
        rates = [
            nightly_rate(r.base_rate_paise, list(r.rules), d)[0]
            for d in nights(check_in, check_out)
        ]
        rooms.append(
            {
                "room_type_id": r.id,
                "slug": r.slug,
                "name": r.name,
                "description": r.description,
                "sleeps": r.capacity_total,
                "bedrooms": r.bedrooms,
                "beds": r.beds,
                "amenities": sorted(cat.room_amenities(r)),
                "photos": list(r.photos),
                "fits_guests": guests <= r.capacity_total,
                "available": avail.get(r.id, {}).get("available", False),
                "units_free": avail.get(r.id, {}).get("min_units_free", 0),
                "rooms_total_paise": sum(rates),
                "nightly_paise": rates,
            }
        )
    room0 = cat.rooms[prop.room_ids[0]] if prop.room_ids else None
    return {
        "slug": prop.slug,
        "name": prop.name,
        "region": prop.region,
        "area": prop.area,
        "description": prop.description,
        "tags": sorted(prop.tags),
        "amenities": sorted(prop.amenities),
        "hero_photo": prop.hero_photo,
        "photos": list(prop.photos),
        "policies": prop.policies,
        "addons": [
            {
                "slug": a.slug,
                "name": a.name,
                "unit": a.unit,
                "price_paise": a.price_paise,
                "description": a.description,
            }
            for a in (cat.addons_for(room0) if room0 else [])
        ],
        "check_in": check_in.isoformat(),
        "check_out": check_out.isoformat(),
        "guests": guests,
        "tax_rate_pct": st.services.settings.tax_rate_pct,
        "rooms": rooms,
    }


# ---------------------------------------------------------------- holds + demo payment


async def _hold_view(st: AppState, hold_id: uuid.UUID) -> dict:
    async with st.services.sm() as s:
        h = await s.get(Hold, hold_id)
        if h is None:
            raise ApiError("NOT_FOUND", "Hold not found.")
        q = await s.get(Quote, h.quote_id)
        ref = await s.scalar(select(Booking.reference).where(Booking.hold_id == h.id))
    status = h.status
    if status == "active" and h.expires_at <= st.services.clock():
        status = "expired"  # the expiry job may not have run yet
    return {
        "hold_id": str(h.id),
        "session_id": str(h.session_id),
        "status": status,
        "expires_at": h.expires_at.isoformat(),
        "check_in": h.check_in.isoformat(),
        "check_out": h.check_out.isoformat(),
        "total_paise": q.total_paise,
        "total_text": format_inr(q.total_paise),
        "breakdown": q.breakdown,
        "guests": q.guests,
        "booking_reference": ref,
    }


@router.get("/holds/{hold_id}")
async def get_hold(hold_id: uuid.UUID, st: AppState = Depends(get_state)) -> dict:
    return await _hold_view(st, hold_id)


class PayIn(BaseModel):
    outcome: str  # "success" | "fail"


@router.post("/holds/{hold_id}/pay")
async def pay(hold_id: uuid.UUID, body: PayIn, st: AppState = Depends(get_state)) -> dict:
    outcome = {"success": "success", "fail": "failed", "failed": "failed"}.get(body.outcome)
    if outcome is None:
        raise ApiError("VALIDATION", 'outcome must be "success" or "fail"')
    try:
        res = await pay_hold(
            st.services.sm, hold_id=hold_id, outcome=outcome, now=st.services.clock()
        )
    except ToolFailure as e:
        raise ApiError(e.code, e.message) from None
    st.services.availability.invalidate_room(res["room_type_id"])
    view = await _hold_view(st, hold_id)
    sid = uuid.UUID(view["session_id"])
    if res["status"] == "paid":
        await _mark_paid(st, sid, view)
        text = (
            f"Payment received (demo). You're booked! Reference {view['booking_reference']}, "
            f"total {view['total_text']}."
        )
    else:
        text = (
            "The payment didn't go through (demo). Your hold is still active, so you can try again."
        )
    async with st.services.sm() as s, s.begin():  # keep it in the transcript (reload-safe)
        s.add(
            Message(
                session_id=sid,
                role="assistant",
                text=text,
                payload={"chips": [], "cards": [], "route": "payment"},
            )
        )
    await st.registry.to_session(
        sid, {"type": "assistant_message", "turn_id": None, "text": text, "cards": [], "chips": []}
    )
    await st.registry.to_admins(
        {
            "type": "session_updated",
            "session_id": str(sid),
            "stage": "paid" if res["status"] == "paid" else "hold",
        }
    )
    return {**view, "payment": outcome}


async def _mark_paid(st: AppState, sid: uuid.UUID, view: dict) -> None:
    async with st.services.sm() as s, s.begin():
        row = await s.get(TripStateRow, sid, with_for_update=True)
        if row is None:
            return
        state = TripState.model_validate(row.state)
        if state.hold and state.hold.hold_id == view["hold_id"]:
            state.hold.status = "paid"
            state.stage = "paid"
            state.version = row.version + 1
            row.state, row.version = state.model_dump(mode="json"), state.version
    await st.registry.to_session(sid, {"type": "state", "state": state.model_dump(mode="json")})
