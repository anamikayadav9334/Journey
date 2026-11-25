from datetime import date
from decimal import Decimal

import pytest

from app.core.pricing import (
    AddonInput,
    GuestCount,
    PricingError,
    RateRuleInput,
    calculate_price,
    nightly_rate,
    round_rupee,
)

BREAKFAST = AddonInput("breakfast", "Breakfast", "per_person_per_night", 45_000)
PICKUP = AddonInput("airport-pickup", "Airport pickup", "per_vehicle", 180_000, vehicle_capacity=4)
LATE = AddonInput("late-checkout", "Late checkout", "per_stay", 250_000)
EXTRA_BED = AddonInput("extra-bed", "Extra bed", "per_night", 120_000)
WEEKEND_15 = RateRuleInput("weekend", Decimal(15), weekdays=(4, 5))
SEASON_GOA = RateRuleInput("season", Decimal(30), start_md="12-20", end_md="01-05")


def price(**kw):
    defaults = dict(rules=[], guests=GuestCount(2), addons=[], tax_rate_pct=12)
    return calculate_price(**{**defaults, **kw})


def test_golden_vector_casa_azul():
    """Spec 11.3: ₹18,500 × 2 nights, 4 adults, breakfast ₹450 pp/night -> ₹45,472."""
    r = price(
        base_rate_paise=1_850_000,
        check_in=date(2026, 12, 1),
        check_out=date(2026, 12, 3),
        guests=GuestCount(4),
        addons=[BREAKFAST],
    )
    assert r.rooms_paise == 3_700_000
    assert r.addons_paise == 360_000
    assert r.subtotal_paise == 4_060_000
    assert r.tax_paise == 487_200
    assert r.total_paise == 4_547_200
    assert r.addons[0].quantity == 8


def test_weekend_uplift_fri_sat_nights_only():
    # Thu 26 -> Sun 29 Nov: Thu base, Fri +15%, Sat +15%
    r = price(
        base_rate_paise=1_690_000,
        rules=[WEEKEND_15],
        check_in=date(2026, 11, 26),
        check_out=date(2026, 11, 29),
    )
    assert [n.rate_paise for n in r.nights] == [1_690_000, 1_943_500, 1_943_500]
    assert r.nights[1].rules == ["weekend +15%"]
    assert r.rooms_paise == 5_577_000


@pytest.mark.parametrize(
    "night, in_season",
    [
        (date(2026, 12, 19), False),
        (date(2026, 12, 20), True),
        (date(2026, 12, 31), True),
        (date(2027, 1, 1), True),
        (date(2027, 1, 5), True),
        (date(2027, 1, 6), False),
    ],
)
def test_season_wraps_year_end(night, in_season):
    rate, applied = nightly_rate(1_850_000, [SEASON_GOA], night)
    assert rate == (2_405_000 if in_season else 1_850_000)
    assert bool(applied) == in_season


def test_rules_stack_multiplicatively_and_round_half_up():
    # Sat 26 Dec at Palm Shade: 16,900 × 1.15 × 1.30 = 25,265.5 -> 25,266
    rate, applied = nightly_rate(1_690_000, [WEEKEND_15, SEASON_GOA], date(2026, 12, 26))
    assert rate == 2_526_600
    assert len(applied) == 2


def test_round_rupee_half_up():
    assert round_rupee(Decimal(3450)) == 3500  # ₹34.50 -> ₹35 (not banker's ₹34)
    assert round_rupee(Decimal(3449)) == 3400
    assert round_rupee(Decimal(38295)) == 38300


def test_tax_rounds_to_whole_rupee():
    r = price(base_rate_paise=650_300, check_in=date(2026, 12, 1), check_out=date(2026, 12, 2))
    assert r.tax_paise == 78_000  # 12% of ₹6,503 = ₹780.36 -> ₹780
    assert r.total_paise == 728_300


def test_addon_units():
    r = price(
        base_rate_paise=1_100_000,
        check_in=date(2026, 12, 1),
        check_out=date(2026, 12, 4),  # 3 nights
        guests=GuestCount(2, children_ages=(3, 8), children=2),
        addons=[BREAKFAST, PICKUP, LATE, EXTRA_BED],
    )
    qty = {a.slug: a.quantity for a in r.addons}
    assert qty == {
        "breakfast": 9,  # 2 adults + child aged 8 (age 3 free) × 3 nights
        "airport-pickup": 1,  # 4 guests, car of 4
        "late-checkout": 1,
        "extra-bed": 3,
    }
    assert r.addons_paise == 9 * 45_000 + 180_000 + 250_000 + 3 * 120_000


def test_per_vehicle_rounds_up_and_unknown_child_ages_pay():
    g = GuestCount(3, children=2, children_ages=(4,))  # one child age unknown -> pays
    r = price(
        base_rate_paise=980_000,
        check_in=date(2026, 12, 1),
        check_out=date(2026, 12, 2),
        guests=g,
        addons=[PICKUP, BREAKFAST],
    )
    qty = {a.slug: a.quantity for a in r.addons}
    assert qty == {"airport-pickup": 2, "breakfast": 4}


def test_two_units_double_room_cost():
    r = price(
        base_rate_paise=890_000,
        check_in=date(2026, 12, 1),
        check_out=date(2026, 12, 3),
        units=2,
    )
    assert r.rooms_paise == 3_560_000


@pytest.mark.parametrize(
    "addon",
    [
        AddonInput("x", "X", "per_fortnight", 100),
        AddonInput("y", "Y", "per_vehicle", 100, vehicle_capacity=None),
    ],
)
def test_bad_addons_raise(addon):
    with pytest.raises(PricingError):
        price(
            base_rate_paise=100_000,
            check_in=date(2026, 12, 1),
            check_out=date(2026, 12, 2),
            addons=[addon],
        )


@pytest.mark.parametrize(
    "kw",
    [
        dict(check_in=date(2026, 12, 2), check_out=date(2026, 12, 2)),
        dict(check_in=date(2026, 12, 1), check_out=date(2026, 12, 2), guests=GuestCount(0)),
        dict(check_in=date(2026, 12, 1), check_out=date(2026, 12, 2), units=0),
    ],
)
def test_invalid_inputs_raise(kw):
    with pytest.raises(PricingError):
        price(base_rate_paise=100_000, **kw)


def test_breakdown_serialises():
    r = price(base_rate_paise=100_000, check_in=date(2026, 12, 1), check_out=date(2026, 12, 2))
    d = r.to_dict()
    assert d["total_paise"] == 112_000 and d["tax_rate_pct"] == "12"
    assert d["nights"] == [{"date": "2026-12-01", "rate_paise": 100_000, "rules": []}]
