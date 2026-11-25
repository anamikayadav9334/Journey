from dataclasses import replace
from datetime import date

from app.core.ranking import (
    RELAXATION_ORDER,
    Candidate,
    Criteria,
    cheaper,
    hard_filter_failures,
    rank,
    relaxation_steps,
)


def cand(rid, pid, name, region, area, cap, price, amen=(), tags=(), bedrooms=1, **kw):
    return Candidate(
        property_id=pid,
        property_name=name,
        region=region,
        area=area,
        city="Goa",
        room_type_id=rid,
        room_name=f"room{rid}",
        capacity_adults=cap,
        capacity_total=cap,
        bedrooms=bedrooms,
        amenities=frozenset(amen),
        tags=frozenset(tags),
        nightly_paise=price * 100,
        **kw,
    )


CASA_POOL = cand(1, 1, "Casa Azul", "North Goa", "Anjuna", 4, 18500,
                 ["private_pool", "kitchen", "wifi"], ["villa"], bedrooms=2)  # fmt: skip
CASA_GARDEN = cand(2, 1, "Casa Azul", "North Goa", "Anjuna", 2, 8900, ["shared_pool", "wifi"])
CASA_FAMILY = cand(3, 1, "Casa Azul", "North Goa", "Anjuna", 6, 26000,
                   ["private_pool", "kitchen"], ["villa"], bedrooms=3)  # fmt: skip
PALM_POOL = cand(4, 2, "Palm Shade", "North Goa", "Assagao", 4, 16900,
                 ["private_pool", "wifi"], ["villa"], bedrooms=2)  # fmt: skip
SEA_FAMILY = cand(5, 3, "Sea Breeze", "South Goa", "Palolem", 5, 9800, ["wifi", "sea_view"])
ALL = [CASA_POOL, CASA_GARDEN, CASA_FAMILY, PALM_POOL, SEA_FAMILY]


def ids(ranked):
    return [r.candidate.room_type_id for r in ranked]


def test_hard_filters():
    crit = Criteria(region="North Goa", adults=5)
    assert hard_filter_failures(CASA_GARDEN, crit) == ["capacity"]
    assert hard_filter_failures(SEA_FAMILY, crit) == ["region"]
    assert hard_filter_failures(replace(CASA_FAMILY, available=False), crit) == ["availability"]
    assert hard_filter_failures(
        CASA_GARDEN, Criteria(adults=2, amenities_required=frozenset({"private_pool"}))
    ) == ["amenities"]


def test_happy_path_goa_3_friends_private_under_20k():
    crit = Criteria(
        region="North Goa", adults=3, room_prefs=frozenset({"private"}), budget_max_paise=2_000_000
    )
    ranked = rank(ALL, crit)
    assert ids(ranked) == [4, 1]  # both private pool villas; cheaper scores higher on budget fit
    assert all(not r.over_budget for r in ranked)
    assert ranked[0].components["preference"] == 1.0


def test_over_budget_hidden_unless_relaxed_and_labelled():
    crit = Criteria(region="North Goa", adults=5, budget_max_paise=2_000_000)
    assert rank(ALL, crit) == []
    ranked = rank(ALL, crit, allow_over_budget=True)
    assert ids(ranked) == [3] and ranked[0].over_budget


def test_no_private_pool_in_south_goa():
    crit = Criteria(region="South Goa", adults=2, amenities_required=frozenset({"private_pool"}))
    assert rank(ALL, crit) == []


def test_nice_amenities_raise_score():
    crit = Criteria(region="North Goa", adults=2, amenities_nice=frozenset({"kitchen"}))
    ranked = rank(ALL, crit)
    assert ranked[0].candidate.room_type_id in (1, 3)  # the ones with a kitchen


def test_cheaper_within_constraints():
    crit = Criteria(region="North Goa", adults=2)
    ranked = rank(ALL, crit)
    out = cheaper(ranked, than_paise=CASA_POOL.nightly_paise)
    assert ids(out) == [2, 4]
    assert cheaper(ranked, than_paise=CASA_GARDEN.nightly_paise) == []


def test_split_rooms_capacity_per_unit():
    crit = Criteria(region="North Goa", adults=4, units=2, property_id=1)
    assert 2 in ids(rank([replace(CASA_GARDEN, units_free=3)], crit))
    assert rank([replace(CASA_GARDEN, units_free=1)], crit) == []


def test_relaxation_order_and_labels():
    crit = Criteria(region="North Goa", area="Anjuna", city="Goa", adults=4,
                    budget_max_paise=2_000_000)  # fmt: skip
    steps = relaxation_steps(
        crit,
        date(2026, 12, 4),
        date(2026, 12, 6),
        today=date(2026, 11, 25),
        selected_property=1,
        selected_room=3,
    )
    names = [s.name for s in steps]
    assert names == ["dates_shift", "dates_shift", *RELAXATION_ORDER[1:]]
    assert (steps[0].check_in, steps[1].check_in) == (date(2026, 12, 3), date(2026, 12, 5))
    assert steps[2].criteria.area is None and steps[2].criteria.region == "North Goa"
    assert steps[3].criteria.budget_max_paise == 2_300_000
    assert steps[4].criteria.units == 2
    assert 3 in steps[5].criteria.exclude_room_type_ids
    assert all(s.label for s in steps)


def test_relaxation_skips_past_dates_and_widens_region_to_city():
    crit = Criteria(region="South Goa", city="Goa", adults=2)
    today = date(2026, 12, 4)
    steps = relaxation_steps(crit, today, date(2026, 12, 6), today=today, selected_property=None)
    assert [s.name for s in steps] == ["dates_shift", "nearby_area"]
    assert steps[1].criteria.region is None
    widened = rank(ALL, replace(steps[1].criteria, amenities_required=frozenset({"private_pool"})))
    assert {r.candidate.region for r in widened} == {"North Goa"}  # suggest North Goa villas
