"""A tiny in-memory Catalog (no DB) for planner / grounding unit tests."""

from app.core.state import MinStay
from app.services.catalog import AddonC, Catalog, PropertyC, RoomC


def _room(id, pid, slug, name, cap, rate, amen, unknown=()):
    return RoomC(
        id=id,
        property_id=pid,
        slug=slug,
        name=name,
        description="",
        capacity_adults=cap,
        capacity_total=cap,
        bedrooms=1,
        beds="",
        amenities=frozenset(amen),
        unknown_fields=tuple(unknown),
        photos=(),
        base_rate_paise=rate * 100,
        units_total=2,
        rules=(),
    )


def _prop(id, slug, name, region, area, rooms, policies=None, min_stay=None):
    return PropertyC(
        id=id,
        slug=slug,
        name=name,
        region=region,
        area=area,
        city=region,
        description="",
        tags=frozenset(),
        amenities=frozenset(),
        hero_photo=None,
        photos=(),
        policies=policies or {},
        min_stay=min_stay or [],
        room_ids=rooms,
    )


def make_catalog() -> Catalog:
    rooms = {
        1: _room(
            1,
            1,
            "private-pool-villa",
            "Private Pool Villa",
            4,
            18500,
            ["private_pool", "kitchen", "wifi"],
            ["pool_heating"],
        ),
        2: _room(2, 1, "garden-suite", "Garden Suite", 2, 8900, ["shared_pool", "garden"]),
        3: _room(3, 2, "pool-cottage", "Pool Cottage", 4, 16900, ["private_pool", "garden"]),
        4: _room(4, 3, "heritage-room", "Heritage Room", 2, 7800, ["wifi"]),
    }
    props = {
        1: _prop(
            1,
            "casa-azul-villas",
            "Casa Azul Villas",
            "North Goa",
            "Anjuna",
            [1, 2],
            {"pets": "Pets are not allowed.", "deposit": "Deposit ₹5,000 refundable."},
        ),
        2: _prop(
            2,
            "palm-shade-villa",
            "Palm Shade Villa",
            "North Goa",
            "Assagao",
            [3],
            {"pets": "Small pets are allowed for a fee of ₹1,000 per stay."},
        ),
        3: _prop(
            3,
            "haveli-rajwada",
            "Haveli Rajwada",
            "Udaipur",
            "Old City",
            [4],
            min_stay=[MinStay((4, 5), 2)],
        ),
    }
    addons = [AddonC(1, 1, "breakfast", "Breakfast", "per_person_per_night", 45000, None, (), "")]
    return Catalog(version="t", properties=props, rooms=rooms, addons=addons)


VOCAB = [
    "private_pool",
    "shared_pool",
    "kitchen",
    "wifi",
    "ac",
    "sea_view",
    "garden",
    "heating",
    "gym",
    "spa",
]
