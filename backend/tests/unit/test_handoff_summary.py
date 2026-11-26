from datetime import UTC, date, datetime

from app.schemas.trip import Destination, Guests, QuoteRef, Selected, TripState
from app.services.handoff import build_summary
from tests.unit.catalog_fixture import make_catalog


def test_summary_is_built_from_state_only():
    st = TripState(
        destination=Destination(region="North Goa", area="Anjuna"),
        check_in=date(2026, 12, 11),
        check_out=date(2026, 12, 13),
        guests=Guests(adults=4),
        selected=Selected(property_id=1, room_type_id=1),
        quote=QuoteRef(
            quote_id="q1", total_paise=4547200, breakdown={}, valid_until=datetime.now(UTC)
        ),
        stage="quote",
    )
    s = build_summary(st, make_catalog(), "money_complaint")
    assert s == {
        "reason": "money_complaint",
        "destination": "Anjuna",
        "check_in": "2026-12-11",
        "check_out": "2026-12-13",
        "adults": 4,
        "children": 0,
        "property": "Casa Azul Villas",
        "room": "Private Pool Villa",
        "quote_total_paise": 4547200,
        "hold_id": None,
        "stage": "quote",
    }


def test_summary_empty_trip():
    s = build_summary(TripState(), make_catalog(), "asked_for_human")
    assert s["destination"] is None and s["room"] is None and s["stage"] == "discover"
