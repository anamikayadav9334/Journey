"""Seed JSON matches the spec (section 23) — no DB needed."""

from seed.seed import load_seed_data


def _data():
    return load_seed_data()[0]


def test_counts():
    d = _data()
    assert len(d.properties) == 6
    assert len(d.rooms) == 17
    assert 8 <= len(d.faqs) <= 10


def test_spec_rates_and_capacity():
    rooms = {(r.property, r.slug): r for r in _data().rooms}
    pool = rooms[("casa-azul-villas", "private-pool-villa")]
    assert (pool.base_rate, pool.capacity_total, pool.bedrooms, pool.units_total) == (
        18500,
        4,
        2,
        2,
    )
    assert set(pool.amenities) == {"private_pool", "kitchen", "wifi", "ac", "parking"}
    assert "pool_heating" in pool.unknown_fields
    assert rooms[("casa-azul-villas", "family-pool-villa")].units_total == 1
    assert rooms[("casa-azul-villas", "garden-suite")].capacity_total == 2
    assert rooms[("pine-crest-lodge", "family-cabin")].capacity_total == 5
    assert rooms[("backwater-bliss", "deluxe-houseboat")].base_rate == 12000


def test_no_weekend_uplift_for_casa_azul():
    rules = _data().rate_rules
    assert not [r for r in rules if r.property == "casa-azul-villas" and r.kind == "weekend"]
    weekend = [r for r in rules if r.kind == "weekend"]
    assert [(r.property, r.weekdays, r.pct_change) for r in weekend] == [
        ("palm-shade-villa", [4, 5], 15)
    ]


def test_no_private_pools_in_south_goa():
    d = _data()
    south = {p.slug for p in d.properties if p.region == "South Goa"}
    assert not [r for r in d.rooms if r.property in south and "private_pool" in r.amenities]


def test_breakfast_not_offered_on_houseboats():
    assert not [
        a for a in _data().addons if a.slug == "breakfast" and a.property == "backwater-bliss"
    ]


def test_data_version_is_stable():
    assert load_seed_data()[1] == load_seed_data()[1]
