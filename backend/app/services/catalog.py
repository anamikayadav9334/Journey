"""In-memory catalog, reloaded when `data_version` changes (section 20). Single worker (D4)."""

import asyncio
import time
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.pricing import AddonInput, RateRuleInput
from app.core.state import MinStay
from app.models import Ad, Addon, MinStayRule, Policy, Property, RateRule, RoomType

# Property-level amenities that apply to every room there (others are per-room).
PROPERTY_WIDE_AMENITIES = frozenset(
    {"pet_friendly", "garden", "parking", "beach_access", "restaurant", "gym", "spa"}
)
VERSION_CHECK_EVERY_S = 10.0


@dataclass(frozen=True)
class AddonC:
    id: int
    property_id: int | None
    slug: str
    name: str
    unit: str
    price_paise: int
    vehicle_capacity: int | None
    tags: tuple[str, ...]
    description: str

    def applies_to(self, room: "RoomC") -> bool:
        if self.property_id is not None and self.property_id != room.property_id:
            return False
        room_tags = [t.split(":", 1)[1] for t in self.tags if t.startswith("room:")]
        return not room_tags or room.slug in room_tags

    def as_input(self) -> AddonInput:
        return AddonInput(self.slug, self.name, self.unit, self.price_paise, self.vehicle_capacity)


@dataclass(frozen=True)
class RoomC:
    id: int
    property_id: int
    slug: str
    name: str
    description: str
    capacity_adults: int
    capacity_total: int
    bedrooms: int
    beds: str
    amenities: frozenset[str]
    unknown_fields: tuple[str, ...]
    photos: tuple[str, ...]
    base_rate_paise: int
    units_total: int
    rules: tuple[RateRuleInput, ...]


@dataclass
class PropertyC:
    id: int
    slug: str
    name: str
    region: str
    area: str
    city: str
    description: str
    tags: frozenset[str]
    amenities: frozenset[str]
    hero_photo: str | None
    photos: tuple[str, ...]
    policies: dict[str, str] = field(default_factory=dict)
    min_stay: list[MinStay] = field(default_factory=list)
    room_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class AdC:
    id: int
    slug: str
    kind: str  # experience | addon_deal | property
    title: str
    body: str
    price_text: str | None
    region: str | None
    rules: dict
    target_property_id: int | None
    addon_id: int | None


@dataclass
class Catalog:
    version: str
    properties: dict[int, PropertyC]
    rooms: dict[int, RoomC]
    addons: list[AddonC]
    ads: list[AdC] = field(default_factory=list)

    def room_amenities(self, room: RoomC) -> frozenset[str]:
        prop = self.properties[room.property_id]
        return room.amenities | (prop.amenities & PROPERTY_WIDE_AMENITIES)

    def addons_for(self, room: RoomC) -> list[AddonC]:
        return [a for a in self.addons if a.applies_to(room)]


async def load_catalog(session: AsyncSession) -> Catalog:
    props = {
        p.id: PropertyC(
            id=p.id,
            slug=p.slug,
            name=p.name,
            region=p.region,
            area=p.area,
            city=p.city,
            description=p.description,
            tags=frozenset(p.tags),
            amenities=frozenset(p.amenities),
            hero_photo=p.hero_photo,
            photos=tuple(p.photos),
        )
        for p in (await session.scalars(select(Property))).all()
    }
    rules: dict[int, list[RateRuleInput]] = {}
    for r in (await session.scalars(select(RateRule).order_by(RateRule.id))).all():
        rules.setdefault(r.room_type_id, []).append(
            RateRuleInput(
                kind=r.kind,
                pct_change=Decimal(r.pct_change),
                start_md=r.start_md,
                end_md=r.end_md,
                weekdays=tuple(r.weekdays) if r.weekdays else None,
            )
        )
    rooms = {}
    for r in (await session.scalars(select(RoomType).order_by(RoomType.id))).all():
        rooms[r.id] = RoomC(
            id=r.id,
            property_id=r.property_id,
            slug=r.slug,
            name=r.name,
            description=r.description,
            capacity_adults=r.capacity_adults,
            capacity_total=r.capacity_total,
            bedrooms=r.bedrooms,
            beds=r.beds,
            amenities=frozenset(r.amenities),
            unknown_fields=tuple(r.unknown_fields),
            photos=tuple(r.photos),
            base_rate_paise=r.base_rate_paise,
            units_total=r.units_total,
            rules=tuple(rules.get(r.id, [])),
        )
        props[r.property_id].room_ids.append(r.id)
    for p in (await session.scalars(select(Policy))).all():
        props[p.property_id].policies[p.topic] = p.text
    for m in (await session.scalars(select(MinStayRule))).all():
        props[m.property_id].min_stay.append(
            MinStay(checkin_weekdays=tuple(m.checkin_weekdays), min_nights=m.min_nights)
        )
    addons = [
        AddonC(
            id=a.id,
            property_id=a.property_id,
            slug=a.slug,
            name=a.name,
            unit=a.unit,
            price_paise=a.price_paise,
            vehicle_capacity=a.vehicle_capacity,
            tags=tuple(a.tags),
            description=a.description,
        )
        for a in (await session.scalars(select(Addon).order_by(Addon.id))).all()
    ]
    ads = [
        AdC(
            id=a.id,
            slug=a.slug,
            kind=a.kind,
            title=a.title,
            body=a.body,
            price_text=a.price_text,
            region=a.region,
            rules=dict(a.rules or {}),
            target_property_id=a.target_property_id,
            addon_id=a.addon_id,
        )
        for a in (await session.scalars(select(Ad).where(Ad.active).order_by(Ad.id))).all()
    ]
    version = await session.scalar(select(func.max(Property.data_version))) or ""
    return Catalog(version=version, properties=props, rooms=rooms, addons=addons, ads=ads)


class CatalogService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self._sm = sessionmaker
        self._catalog: Catalog | None = None
        self._checked_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> Catalog:
        now = time.monotonic()
        if self._catalog and now - self._checked_at < VERSION_CHECK_EVERY_S:
            return self._catalog
        async with self._lock:
            async with self._sm() as s:
                version = await s.scalar(select(func.max(Property.data_version))) or ""
                if self._catalog is None or self._catalog.version != version:
                    self._catalog = await load_catalog(s)
            self._checked_at = time.monotonic()
            return self._catalog

    def invalidate(self) -> None:
        self._catalog = None
