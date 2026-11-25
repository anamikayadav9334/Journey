"""The FACTS block (7.2 #6): everything the reply may state, each with a fact_id."""

from typing import Any

from app.core.dates import format_range
from app.core.money import format_inr
from app.schemas.trip import TripState


class Facts:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, type: str, **data: Any) -> str:
        fid = f"F{len(self.items) + 1}"
        self.items.append({"id": fid, "type": type, **data})
        return fid

    def of_type(self, *types: str) -> list[dict]:
        return [f for f in self.items if f["type"] in types]

    def first(self, type: str) -> dict | None:
        found = self.of_type(type)
        return found[0] if found else None

    def ids(self) -> set[str]:
        return {f["id"] for f in self.items}


def inr(paise: int | None) -> str | None:
    return format_inr(paise) if paise is not None else None


def words(slug: str) -> str:
    return slug.replace("_", " ")


def trip_fact(state: TripState) -> dict[str, Any]:
    g = state.guests
    has_dates = state.check_in and state.check_out
    dates = format_range(state.check_in, state.check_out) if has_dates else None
    return {
        "destination": state.destination.area or state.destination.region,
        "region": state.destination.region,
        "dates": dates,
        "check_in": state.check_in.isoformat() if state.check_in else None,
        "check_out": state.check_out.isoformat() if state.check_out else None,
        "dates_confirmed": state.dates_confirmed,
        "nights": state.nights,
        "adults": g.adults,
        "children": g.children or len(g.children_ages),
        "total_guests": (g.adults or 0) + max(g.children, len(g.children_ages)),
        "budget_per_night": inr(state.budget.max_per_night_paise),
        "budget_per_night_paise": state.budget.max_per_night_paise,
        "must_have": [words(a) for a in state.amenities_required],
        "preferences": [words(p) for p in state.room_prefs + state.amenities_nice],
        "missing": state.missing,
    }
