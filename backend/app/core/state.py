"""Delta merge + validation (sections 8.2, 8.3). Pure: never mutates its input.

The LLM proposes deltas on whitelisted paths; code applies them, resolves dates,
derives fields and reports problems as Issues for the planner.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.core.dates import date_issues, resolve_dates
from app.schemas.trip import DateExpression, Delta, Issue, TripState

MAX_SPECIAL_REQUESTS = 5
MAX_REQUEST_LEN = 200
MAX_ADULTS = 12

# path -> (kind, python type). The LLM gives budgets in rupees; code stores paise (D10).
SCALAR_PATHS: dict[str, Any] = {
    "destination.region": str,
    "destination.area": str,
    "guests.adults": int,
    "guests.children": int,
    "budget.max_per_night_rupees": int,  # alias -> budget.max_per_night_paise
    "budget.flexible": bool,
    "language": str,
}
LIST_PATHS: dict[str, Any] = {
    "guests.children_ages": int,
    "room_prefs": str,
    "amenities_required": str,
    "amenities_nice": str,
    "special_requests": str,
    "addons": str,  # add-on slugs; validated against the room at pricing time
}
WHITELIST = frozenset(SCALAR_PATHS) | frozenset(LIST_PATHS)
AMENITY_PATHS = ("amenities_required", "amenities_nice")
STAGE_ORDER = ["discover", "recommend", "quote", "hold", "paid"]


@dataclass(frozen=True)
class RoomLimits:
    """Capacity of the selected room (from the catalog), for capacity_exceeded."""

    room_type_id: int
    capacity_adults: int
    capacity_total: int


@dataclass(frozen=True)
class MinStay:
    checkin_weekdays: tuple[int, ...]
    min_nights: int


@dataclass
class MergeResult:
    state: TripState
    issues: list[Issue] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)  # paths that actually changed
    ignored: list[dict] = field(default_factory=list)  # rejected deltas (for logging)


def _get(state: TripState, path: str) -> Any:
    obj: Any = state
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def _set(state: TripState, path: str, value: Any) -> None:
    *parents, leaf = path.split(".")
    obj: Any = state
    for part in parents:
        obj = getattr(obj, part)
    setattr(obj, leaf, value)


def _coerce(value: Any, typ: Any) -> Any:
    return TypeAdapter(typ).validate_python(value, strict=False)


def _apply_delta(
    state: TripState, d: Delta, vocab: frozenset[str], result: MergeResult
) -> str | None:
    """Apply one delta in place on the (already copied) state. Returns changed path or None."""
    path = d.path
    if path not in WHITELIST:
        result.ignored.append({"delta": d.model_dump(), "reason": "path_not_whitelisted"})
        return None

    # budget alias
    if path == "budget.max_per_night_rupees":
        if d.op == "clear":
            new = None
        elif d.op == "set":
            try:
                rupees = _coerce(d.value, int)
            except ValidationError:
                result.ignored.append({"delta": d.model_dump(), "reason": "invalid_value"})
                return None
            if rupees <= 0:
                result.issues.append(Issue(code="budget_invalid", detail={"value": rupees}))
                return None
            new = rupees * 100
        else:
            result.ignored.append({"delta": d.model_dump(), "reason": "bad_op"})
            return None
        if state.budget.max_per_night_paise == new:
            return None
        state.budget.max_per_night_paise = new
        return "budget.max_per_night_paise"

    if path in SCALAR_PATHS:
        typ = SCALAR_PATHS[path]
        if d.op == "clear":
            default = 0 if path == "guests.children" else (False if typ is bool else None)
            new = default
        elif d.op == "set":
            try:
                new = _coerce(d.value, typ)
            except ValidationError:
                result.ignored.append({"delta": d.model_dump(), "reason": "invalid_value"})
                return None
            if isinstance(new, str):
                new = new.strip() or None
            if path == "language" and new not in ("en", "hinglish"):
                result.ignored.append({"delta": d.model_dump(), "reason": "invalid_value"})
                return None
        else:
            result.ignored.append({"delta": d.model_dump(), "reason": "bad_op"})
            return None
        if _get(state, path) == new:
            return None
        _set(state, path, new)
        return path

    # list paths
    typ = LIST_PATHS[path]
    current = list(_get(state, path))
    if d.op == "clear":
        new_list: list = []
    else:
        raw = d.value if isinstance(d.value, list) else [d.value]
        try:
            items = [_coerce(v, typ) for v in raw if v is not None]
        except ValidationError:
            result.ignored.append({"delta": d.model_dump(), "reason": "invalid_value"})
            return None
        if typ is str:
            items = [i.strip() for i in items if i.strip()]
            if path == "special_requests":
                items = [i[:MAX_REQUEST_LEN] for i in items]
            elif path == "addons":
                items = [i.lower().replace(" ", "-").replace("_", "-") for i in items]
            else:
                items = [i.lower() for i in items]
        if path in AMENITY_PATHS:
            unknown = [i for i in items if i not in vocab]
            if unknown:
                result.issues.append(Issue(code="unknown_amenity", detail={"values": unknown}))
            items = [i for i in items if i in vocab]
        if d.op == "set":
            new_list = list(dict.fromkeys(items))
        elif d.op == "add":
            new_list = list(dict.fromkeys(current + items))
        else:  # remove
            new_list = [c for c in current if c not in items]
        if path == "special_requests" and len(new_list) > MAX_SPECIAL_REQUESTS:
            new_list = new_list[:MAX_SPECIAL_REQUESTS]
            result.issues.append(Issue(code="too_many_requests"))
    if new_list == current:
        return None
    _set(state, path, new_list)
    return path


def _derive(state: TripState) -> None:
    if state.check_in and state.check_out and state.check_out > state.check_in:
        state.nights = (state.check_out - state.check_in).days
    else:
        state.nights = None
    missing = []
    if not (state.destination.region or state.destination.area):
        missing.append("destination")
    if not (state.check_in and state.check_out):
        missing.append("dates")
    if state.guests.adults is None:
        missing.append("guests")
    state.missing = missing


def derive(state: TripState) -> None:
    """Recompute nights + missing slots after a code-side change."""
    _derive(state)


def _invalidate(state: TripState, changed: list[str]) -> None:
    """Side effects of section 8.2."""
    if any(p.startswith("destination.") for p in changed):
        state.selected.property_id = None
        state.selected.room_type_id = None
        state.quote = None
        state.last_presented_options = []
        if state.stage in ("recommend", "quote"):
            state.stage = "discover"
    elif any(
        p in ("dates", "guests.adults", "guests.children", "guests.children_ages", "addons")
        for p in changed
    ):
        if state.quote is not None:
            state.quote = None
            if state.stage == "quote":
                state.stage = "recommend"


def merge(
    state: TripState,
    deltas: list[Delta],
    date_expressions: list[DateExpression],
    *,
    today: date,
    amenity_vocab: frozenset[str] | set[str],
) -> MergeResult:
    """Apply deltas + date expressions to a copy of `state`. Does not validate capacity."""
    new = state.model_copy(deep=True)
    result = MergeResult(state=new)
    vocab = frozenset(amenity_vocab)

    for d in deltas:
        path = _apply_delta(new, d, vocab, result)
        if path and path not in result.changed:
            result.changed.append(path)

    if date_expressions:
        res = resolve_dates(
            date_expressions, today=today, check_in=new.check_in, check_out=new.check_out
        )
        for i in res.issues:
            result.issues.append(Issue(code=i["code"], detail={"text": i["text"]}))
        if res.changed:
            new.check_in, new.check_out = res.check_in, res.check_out
            new.date_text = " / ".join(t for t in res.texts if t) or None
            # Relative phrases must be echoed back ("Fri 4 – Sun 6 Dec, right?")
            new.dates_confirmed = not res.relative
            result.changed.append("dates")

    _invalidate(new, result.changed)
    _derive(new)
    return result


def validate(
    state: TripState,
    *,
    today: date,
    room: RoomLimits | None = None,
    min_stay: list[MinStay] | None = None,
) -> list[Issue]:
    """Section 8.3 + capacity + min-stay. Returns issues; never raises."""
    issues = [
        Issue(code=i.pop("code"), detail=i)
        for i in date_issues(state.check_in, state.check_out, today)
    ]
    g = state.guests
    if g.adults is not None and not (1 <= g.adults <= MAX_ADULTS):
        issues.append(Issue(code="adults_out_of_range", detail={"adults": g.adults}))
    if g.children < 0:
        issues.append(Issue(code="children_invalid", detail={"children": g.children}))
    if any(a < 0 or a > 17 for a in g.children_ages):
        issues.append(Issue(code="child_age_invalid", detail={"ages": g.children_ages}))
    b = state.budget.max_per_night_paise
    if b is not None and b <= 0:
        issues.append(Issue(code="budget_invalid", detail={"paise": b}))

    if room and g.adults is not None:
        total = g.adults + max(g.children, len(g.children_ages))
        if g.adults > room.capacity_adults or total > room.capacity_total:
            issues.append(
                Issue(
                    code="capacity_exceeded",
                    detail={
                        "room_type_id": room.room_type_id,
                        "guests": total,
                        "capacity_total": room.capacity_total,
                        "capacity_adults": room.capacity_adults,
                    },
                )
            )

    if min_stay and state.check_in and state.nights:
        for rule in min_stay:
            if state.check_in.weekday() in rule.checkin_weekdays and state.nights < rule.min_nights:
                issues.append(
                    Issue(
                        code="min_stay",
                        detail={"min_nights": rule.min_nights, "nights": state.nights},
                    )
                )
                break
    return issues
