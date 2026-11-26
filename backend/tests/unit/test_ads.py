from dataclasses import replace
from datetime import UTC, datetime

from app.core.ads import (
    MAX_ADS,
    budget_band,
    match_rules,
    panel,
    select_ads,
    select_upsells,
)
from app.schemas.trip import (
    Budget,
    Destination,
    Guests,
    PresentedOption,
    QuoteRef,
    Selected,
    TripState,
)
from app.services.catalog import AdC
from tests.unit.catalog_fixture import make_catalog

GOA = {"region_in": ["North Goa", "South Goa"], "stage_in": ["recommend", "quote"]}


def ad(i, slug, rules, target=None, kind="experience"):
    return AdC(i, slug, kind, f"Title {slug}", "Body", "From ₹1,500", None, rules, target, None)


def catalog_with_ads(*ads, addons=None):
    c = make_catalog()
    c.ads = list(ads)
    if addons is not None:
        c.addons = addons
    return c


def goa_state(**kw):
    base = dict(
        destination=Destination(region="North Goa"), guests=Guests(adults=2), stage="recommend"
    )
    base.update(kw)
    return TripState(**base)


def test_rules_all_must_match_and_give_a_reason():
    c = make_catalog()
    st = goa_state()
    assert match_rules(GOA, st, c) == "because you're in North Goa"
    assert match_rules({"region": "Udaipur"}, st, c) is None
    assert match_rules({"min_guests": 3}, st, c) is None
    assert match_rules({"min_guests": 2}, st, c) == "for groups of 2+"
    assert match_rules({"stage_in": ["quote"]}, st, c) is None
    assert match_rules({"stage_in": ["recommend"]}, st, c) == "for your trip"
    # unknown or empty rules never show (fail closed)
    assert match_rules({"weather": "sunny"}, st, c) is None
    assert match_rules({}, st, c) is None


def test_region_falls_back_to_selected_property():
    c = make_catalog()
    st = TripState(selected=Selected(room_type_id=4), stage="quote")  # haveli room
    assert match_rules({"region": "Udaipur"}, st, c) == "because you're in Udaipur"


def test_budget_band():
    assert budget_band(TripState()) is None
    assert budget_band(TripState(budget=Budget(max_per_night_paise=5_000_00))) == "low"
    assert budget_band(TripState(budget=Budget(max_per_night_paise=12_000_00))) == "mid"
    assert budget_band(TripState(budget=Budget(max_per_night_paise=30_000_00))) == "high"
    st = goa_state(budget=Budget(max_per_night_paise=12_000_00))
    assert match_rules({"budget_band": "mid"}, st, make_catalog()) == "fits your budget"


def test_max_three_ads_and_labelled_sponsored():
    c = catalog_with_ads(*[ad(i, f"a{i}", GOA) for i in range(1, 6)])
    out = select_ads(c, goa_state(), {})
    assert len(out) == MAX_ADS
    assert all(a["sponsored"] and a["reason"] == "because you're in North Goa" for a in out)
    assert [a["rule_id"] for a in out] == ["a1", "a2", "a3"]


def test_frequency_cap_three_turns():
    c = catalog_with_ads(ad(1, "cruise", GOA), ad(2, "other", GOA))
    out = select_ads(c, goa_state(), {"cruise": 3, "other": 2})
    assert [a["slug"] for a in out] == ["other"]


def test_never_advertise_an_already_recommended_property():
    c = catalog_with_ads(ad(1, "similar", GOA, target=2, kind="property"))
    st = goa_state()
    shown = select_ads(c, st, {})
    assert shown[0]["link"] == "/property/palm-shade-villa"
    st.last_presented_options = [PresentedOption(rank=1, property_id=2, room_type_id=3, label="x")]
    assert select_ads(c, st, {}) == []
    st2 = goa_state(selected=Selected(property_id=2))
    assert select_ads(c, st2, {}) == []


def test_no_ads_while_staff_is_chatting():
    c = catalog_with_ads(ad(1, "cruise", {"stage_in": ["human"]}))
    assert select_ads(c, goa_state(stage="human"), {}) == []


def _quote():
    return QuoteRef(quote_id="q", total_paise=1, breakdown={}, valid_until=datetime.now(UTC))


def _addons(c):
    base = c.addons[0]  # breakfast at property 1

    def mk(slug, unit, price):
        return replace(
            base, slug=slug, name=slug.title(), unit=unit, price_paise=price, property_id=None
        )

    return [
        base,
        mk("airport-pickup", "per_vehicle", 1_800_00),
        mk("late-checkout", "per_stay", 2_500_00),
        mk("anniversary-decor", "per_stay", 2_800_00),
        mk("pet-fee", "per_stay", 1_000_00),
    ]


def test_upsell_only_with_an_open_quote():
    c = make_catalog()
    c.addons = _addons(c)
    st = goa_state(selected=Selected(property_id=1, room_type_id=1))
    assert select_upsells(c, st) == []  # no quote yet
    st.stage, st.quote = "quote", _quote()
    ups = select_upsells(c, st)
    assert [u["slug"] for u in ups] == ["breakfast", "airport-pickup"]
    assert ups[0]["price_text"] == "₹450 per person per night"
    assert ups[0]["action"] == {
        "label": "Add to trip",
        "action": "add_addon",
        "payload": {"slug": "breakfast"},
    }
    assert not ups[0]["sponsored"]
    # chosen add-ons drop out; celebration requests bring decor to the top; pet fee never
    st.addons = ["breakfast"]
    st.special_requests = ["it's our anniversary"]
    assert [u["slug"] for u in select_upsells(c, st)] == ["anniversary-decor", "airport-pickup"]
    st.hold = None
    st.stage = "hold"
    assert select_upsells(c, st) == []


def test_panel_puts_upsells_first():
    c = catalog_with_ads(ad(1, "cruise", {"region_in": ["North Goa"], "stage_in": ["quote"]}))
    st = goa_state(stage="quote", quote=_quote(), selected=Selected(property_id=1, room_type_id=1))
    kinds = [x["kind"] for x in panel(c, st, {})]
    assert kinds == ["upsell", "experience"]
