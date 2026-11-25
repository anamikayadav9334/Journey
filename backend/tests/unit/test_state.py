from datetime import UTC, date, datetime

from app.core.state import WHITELIST, MinStay, RoomLimits, merge, validate
from app.schemas.trip import DateExpression, Delta, PresentedOption, QuoteRef, TripState

TODAY = date(2026, 11, 25)
VOCAB = frozenset({"private_pool", "wifi", "kitchen", "sea_view"})


def D(op, path, value=None):
    return Delta(op=op, path=path, value=value)


def run(state=None, deltas=(), dates=()):
    return merge(state or TripState(), list(deltas), list(dates), today=TODAY, amenity_vocab=VOCAB)


def quoted_state() -> TripState:
    return TripState(
        destination={"region": "North Goa"},
        check_in=date(2026, 12, 4),
        check_out=date(2026, 12, 6),
        guests={"adults": 3},
        selected={"property_id": 1, "room_type_id": 1},
        last_presented_options=[PresentedOption(rank=1, property_id=1, room_type_id=1, label="A")],
        quote=QuoteRef(
            quote_id="q1",
            total_paise=1,
            breakdown={},
            valid_until=datetime(2026, 12, 1, tzinfo=UTC),
        ),
        stage="quote",
    )


def test_whitelist_is_tight():
    assert "selected.room_type_id" not in WHITELIST  # LLM never chooses rooms
    assert "quote" not in WHITELIST and "stage" not in WHITELIST
    assert "budget.max_per_night_paise" not in WHITELIST  # LLM speaks rupees


def test_set_scalars_and_derive_missing():
    r = run(deltas=[D("set", "destination.region", "North Goa"), D("set", "guests.adults", "3")])
    s = r.state
    assert s.destination.region == "North Goa"
    assert s.guests.adults == 3  # coerced from "3"
    assert s.missing == ["dates"]
    assert r.changed == ["destination.region", "guests.adults"]


def test_missing_order():
    assert run().state.missing == ["destination", "dates", "guests"]


def test_unknown_path_ignored_and_logged():
    r = run(deltas=[D("set", "quote.total_paise", 1), D("set", "selected.room_type_id", 9)])
    assert r.state == run().state
    assert [i["reason"] for i in r.ignored] == ["path_not_whitelisted"] * 2


def test_invalid_value_ignored():
    r = run(deltas=[D("set", "guests.adults", "four")])
    assert r.state.guests.adults is None
    assert r.ignored[0]["reason"] == "invalid_value"


def test_budget_rupees_to_paise():
    r = run(deltas=[D("set", "budget.max_per_night_rupees", 20000)])
    assert r.state.budget.max_per_night_paise == 2_000_000
    assert r.changed == ["budget.max_per_night_paise"]
    r = run(deltas=[D("set", "budget.max_per_night_rupees", 0)])
    assert r.issues[0].code == "budget_invalid"
    assert r.state.budget.max_per_night_paise is None


def test_list_ops_dedupe_and_vocab():
    s = run(deltas=[D("add", "amenities_required", ["private_pool", "Private_Pool", "jacuzzi"])])
    assert s.state.amenities_required == ["private_pool"]
    assert s.issues[0].code == "unknown_amenity" and s.issues[0].detail["values"] == ["jacuzzi"]
    s2 = run(s.state, [D("add", "amenities_required", "wifi")])
    assert s2.state.amenities_required == ["private_pool", "wifi"]
    s3 = run(s2.state, [D("remove", "amenities_required", "private_pool")])
    assert s3.state.amenities_required == ["wifi"]
    s4 = run(s3.state, [D("clear", "amenities_required")])
    assert s4.state.amenities_required == []


def test_special_requests_capped():
    r = run(deltas=[D("add", "special_requests", [f"req {i}" for i in range(7)])])
    assert len(r.state.special_requests) == 5
    assert r.issues[0].code == "too_many_requests"


def test_input_state_never_mutated():
    s = quoted_state()
    before = s.model_dump()
    run(s, [D("set", "destination.region", "Udaipur"), D("set", "guests.adults", 5)])
    assert s.model_dump() == before


def test_destination_change_clears_selection_quote_options():
    r = run(quoted_state(), [D("set", "destination.region", "South Goa")])
    s = r.state
    assert s.selected.room_type_id is None and s.quote is None
    assert s.last_presented_options == [] and s.stage == "discover"


def test_same_destination_is_not_a_change():
    r = run(quoted_state(), [D("set", "destination.region", "North Goa")])
    assert r.changed == [] and r.state.quote is not None


def test_guest_change_invalidates_quote_keeps_selection():
    r = run(quoted_state(), [D("set", "guests.adults", 4)])
    s = r.state
    assert s.quote is None and s.selected.room_type_id == 1 and s.stage == "recommend"


def test_date_change_invalidates_quote():
    r = run(quoted_state(), dates=[DateExpression(kind="extend", text="one more night")])
    s = r.state
    assert s.check_out == date(2026, 12, 7) and s.nights == 3
    assert s.quote is None and s.selected.room_type_id == 1
    assert "dates" in r.changed


def test_relative_dates_need_confirmation_explicit_dont():
    rel = run(dates=[DateExpression(kind="range", text="next weekend")]).state
    assert rel.dates_confirmed is False and rel.date_text == "next weekend"
    exp = run(dates=[DateExpression(kind="range", text="4-6 dec")]).state
    assert exp.dates_confirmed is True and exp.nights == 2


def test_date_issue_surfaces():
    r = run(dates=[DateExpression(kind="range", text="whenever")])
    assert r.issues[0].code == "date_unclear"


# ---------------------------------------------------------------- validate


def _codes(issues):
    return [i.code for i in issues]


def test_validate_dates_and_guests():
    s = TripState(check_in=date(2026, 11, 20), check_out=date(2026, 11, 19), guests={"adults": 13})
    assert set(_codes(validate(s, today=TODAY))) == {
        "past_dates",
        "check_out_not_after_check_in",
        "adults_out_of_range",
    }
    s = TripState(check_in=date(2026, 12, 1), check_out=date(2026, 12, 20))
    assert _codes(validate(s, today=TODAY)) == ["too_many_nights"]


def test_capacity_exceeded_garden_suite():
    s = TripState(guests={"adults": 4, "children": 1})
    garden = RoomLimits(room_type_id=2, capacity_adults=2, capacity_total=2)
    issues = validate(s, today=TODAY, room=garden)
    assert issues[0].code == "capacity_exceeded" and issues[0].detail["guests"] == 5


def test_capacity_ok():
    s = TripState(guests={"adults": 4})
    villa = RoomLimits(room_type_id=1, capacity_adults=4, capacity_total=4)
    assert validate(s, today=TODAY, room=villa) == []


UDAIPUR = [MinStay(checkin_weekdays=(4, 5), min_nights=2)]


def test_min_stay_friday_one_night():
    s = merge(
        TripState(),
        [],
        [DateExpression(kind="range", text="friday for 1 night")],
        today=TODAY,
        amenity_vocab=VOCAB,
    ).state
    issues = validate(s, today=TODAY, min_stay=UDAIPUR)
    assert _codes(issues) == ["min_stay"] and issues[0].detail == {"min_nights": 2, "nights": 1}


def test_min_stay_ok_cases():
    two_fri = TripState(check_in=date(2026, 11, 27), check_out=date(2026, 11, 29), nights=2)
    one_sun = TripState(check_in=date(2026, 11, 29), check_out=date(2026, 11, 30), nights=1)
    assert validate(two_fri, today=TODAY, min_stay=UDAIPUR) == []
    assert validate(one_sun, today=TODAY, min_stay=UDAIPUR) == []
