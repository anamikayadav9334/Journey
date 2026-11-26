"""Idempotent seed: `python -m seed.seed` (from backend/).

Reads seed/data/*.json (rupees), validates, upserts the catalog (paise), then fills
inventory today..+180 days (IST) and re-applies planted edge cases.
Running it twice yields the same database.
"""

import asyncio
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.money import format_inr
from app.models import Ad, Addon, Faq, MinStayRule, Policy, Property, RateRule, RoomType
from app.models.enums import AD_KINDS, ADDON_UNITS, POLICY_TOPICS
from app.services.inventory import refresh_inventory

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_FILES = [
    "amenities.json",
    "properties.json",
    "rooms.json",
    "rate_rules.json",
    "min_stay_rules.json",
    "policies.json",
    "addons.json",
    "ads.json",
    "faqs.json",
    "overrides.json",
]
PHOTOS_FILE = "photos.json"  # optional: written by scripts/fetch_photos.py


def rupees_to_paise(r: int) -> int:
    return r * 100


# ---------- validation models (catch typos in JSON before touching the DB) ----------


class PropertyIn(BaseModel):
    slug: str
    name: str
    region: str
    area: str
    city: str
    description: str
    lat: float
    lng: float
    tags: list[str]
    amenities: list[str]


class RoomIn(BaseModel):
    property: str
    slug: str
    name: str
    description: str
    capacity_adults: int = Field(ge=1)
    capacity_total: int = Field(ge=1)
    bedrooms: int = Field(ge=1)
    beds: str
    amenities: list[str]
    unknown_fields: list[str]
    base_rate: int = Field(gt=0)  # rupees
    units_total: int = Field(ge=1)


class RateRuleIn(BaseModel):
    property: str
    rooms: str  # "*" or a room slug
    kind: Literal["weekend", "season"]
    start_md: str | None = None
    end_md: str | None = None
    weekdays: list[int] | None = None
    pct_change: int

    @model_validator(mode="after")
    def check_kind(self) -> "RateRuleIn":
        if self.kind == "season" and not (self.start_md and self.end_md):
            raise ValueError("season rule needs start_md and end_md")
        if self.kind == "weekend" and not self.weekdays:
            raise ValueError("weekend rule needs weekdays")
        return self


class MinStayIn(BaseModel):
    property: str
    checkin_weekdays: list[int]
    min_nights: int = Field(ge=2)


class PolicyIn(BaseModel):
    property: str
    topic: str
    text: str

    @field_validator("topic")
    @classmethod
    def known_topic(cls, v: str) -> str:
        if v not in POLICY_TOPICS:
            raise ValueError(f"unknown policy topic {v}")
        return v


class AddonIn(BaseModel):
    property: str | None
    slug: str
    name: str
    unit: str
    price: int = Field(gt=0)  # rupees
    vehicle_capacity: int | None = None
    tags: list[str] = []
    description: str

    @model_validator(mode="after")
    def check_unit(self) -> "AddonIn":
        if self.unit not in ADDON_UNITS:
            raise ValueError(f"unknown add-on unit {self.unit}")
        if self.unit == "per_vehicle" and not self.vehicle_capacity:
            raise ValueError("per_vehicle add-on needs vehicle_capacity")
        return self


class AdIn(BaseModel):
    slug: str
    kind: str
    title: str
    body: str
    price_text: str | None
    region: str | None
    rules: dict
    target_property: str | None = None
    addon: str | None = None  # "property-slug/addon-slug" or "/addon-slug" for global

    @field_validator("kind")
    @classmethod
    def known_kind(cls, v: str) -> str:
        if v not in AD_KINDS:
            raise ValueError(f"unknown ad kind {v}")
        return v


class FaqIn(BaseModel):
    slug: str
    question: str
    answer: str
    keywords: list[str]
    property: str | None = None


class SeedData(BaseModel):
    amenities: list[str]
    properties: list[PropertyIn]
    rooms: list[RoomIn]
    rate_rules: list[RateRuleIn]
    min_stay_rules: list[MinStayIn]
    policies: list[PolicyIn]
    addons: list[AddonIn]
    ads: list[AdIn]
    faqs: list[FaqIn]

    @model_validator(mode="after")
    def cross_refs(self) -> "SeedData":
        props = {p.slug for p in self.properties}
        vocab = set(self.amenities)
        for p in self.properties:
            bad = set(p.amenities) - vocab
            assert not bad, f"{p.slug}: amenities not in vocabulary: {bad}"
        for r in self.rooms:
            assert r.property in props, f"room {r.slug}: unknown property {r.property}"
            assert r.capacity_total >= r.capacity_adults, f"room {r.slug}: capacity"
            bad = set(r.amenities) - vocab
            assert not bad, f"room {r.slug}: amenities not in vocabulary: {bad}"
        refs = [x.property for x in self.rate_rules + self.min_stay_rules + self.policies]
        refs += [a.property for a in self.addons if a.property]
        refs += [a.target_property for a in self.ads if a.target_property]
        for ref in refs:
            assert ref in props, f"unknown property reference {ref}"
        return self


def load_seed_data(data_dir: Path = DATA_DIR) -> tuple[SeedData, str]:
    """Return validated data + data_version (hash of all seed files)."""
    h = hashlib.sha256()
    raw = {}
    for name in DATA_FILES:
        content = (data_dir / name).read_bytes()
        h.update(name.encode() + b"\0" + content)
        raw[name] = json.loads(content)
    photos_path = data_dir / PHOTOS_FILE
    if photos_path.exists():
        content = photos_path.read_bytes()
        h.update(PHOTOS_FILE.encode() + b"\0" + content)
    data = SeedData(
        amenities=raw["amenities.json"]["amenities"],
        properties=raw["properties.json"],
        rooms=raw["rooms.json"],
        rate_rules=raw["rate_rules.json"],
        min_stay_rules=raw["min_stay_rules.json"],
        policies=raw["policies.json"],
        addons=raw["addons.json"],
        ads=raw["ads.json"],
        faqs=raw["faqs.json"],
    )
    return data, h.hexdigest()[:16]


# ---------- upserts ----------


async def _upsert(session: AsyncSession, model, rows: list[dict], conflict, update_cols) -> None:
    if not rows:
        return
    stmt = insert(model).values(rows)
    kwargs = {"constraint": conflict} if isinstance(conflict, str) else {"index_elements": conflict}
    stmt = stmt.on_conflict_do_update(
        **kwargs, set_={c: getattr(stmt.excluded, c) for c in update_cols}
    )
    await session.execute(stmt)


async def seed_catalog(session: AsyncSession, data: SeedData, data_version: str) -> None:
    # Properties (photos/hero_photo are owned by the photo pipeline; never overwritten here)
    prop_rows = [{**p.model_dump(), "data_version": data_version} for p in data.properties]
    await _upsert(
        session,
        Property,
        prop_rows,
        ["slug"],
        ["name", "region", "area", "city", "description", "lat", "lng", "tags", "amenities"]
        + ["data_version"],
    )
    prop_id = dict((await session.execute(select(Property.slug, Property.id))).all())

    # Rooms
    room_rows = []
    for r in data.rooms:
        d = r.model_dump(exclude={"property", "base_rate"})
        room_rows.append(
            {
                **d,
                "property_id": prop_id[r.property],
                "base_rate_paise": rupees_to_paise(r.base_rate),
            }
        )
    await _upsert(
        session,
        RoomType,
        room_rows,
        "uq_room_types_property_slug",
        [c for c in room_rows[0] if c not in ("property_id", "slug")],
    )
    rooms = (await session.execute(select(RoomType.id, RoomType.property_id, RoomType.slug))).all()
    room_id = {(pid, slug): rid for rid, pid, slug in rooms}
    seeded_room_ids = [room_id[(prop_id[r.property], r.slug)] for r in data.rooms]

    # Rate rules + min-stay rules: replace wholesale (nothing references them)
    await session.execute(delete(RateRule).where(RateRule.room_type_id.in_(seeded_room_ids)))
    rate_rows = []
    for rr in data.rate_rules:
        pid = prop_id[rr.property]
        targets = [
            rid for (p, slug), rid in room_id.items() if p == pid and rr.rooms in ("*", slug)
        ]
        assert targets, f"rate rule matches no room: {rr}"
        for rid in targets:
            rate_rows.append(
                {
                    "room_type_id": rid,
                    "kind": rr.kind,
                    "start_md": rr.start_md,
                    "end_md": rr.end_md,
                    "weekdays": rr.weekdays,
                    "pct_change": rr.pct_change,
                }
            )
    if rate_rows:
        await session.execute(insert(RateRule).values(rate_rows))

    await session.execute(
        delete(MinStayRule).where(MinStayRule.property_id.in_(list(prop_id.values())))
    )
    ms_rows = [
        {
            "property_id": prop_id[m.property],
            "checkin_weekdays": m.checkin_weekdays,
            "min_nights": m.min_nights,
        }
        for m in data.min_stay_rules
    ]
    if ms_rows:
        await session.execute(insert(MinStayRule).values(ms_rows))

    # Policies: JSON is the source of truth for seeded properties
    await session.execute(delete(Policy).where(Policy.property_id.in_(list(prop_id.values()))))
    await session.execute(
        insert(Policy).values(
            [
                {"property_id": prop_id[p.property], "topic": p.topic, "text": p.text}
                for p in data.policies
            ]
        )
    )

    # Add-ons (unique on coalesce(property_id,0), slug -> manual upsert)
    existing = {
        (pid, slug): aid
        for aid, pid, slug in (
            await session.execute(select(Addon.id, Addon.property_id, Addon.slug))
        ).all()
    }
    addon_id: dict[tuple[str | None, str], int] = {}
    for a in data.addons:
        pid = prop_id[a.property] if a.property else None
        values = {
            "property_id": pid,
            "slug": a.slug,
            "name": a.name,
            "unit": a.unit,
            "price_paise": rupees_to_paise(a.price),
            "vehicle_capacity": a.vehicle_capacity,
            "tags": a.tags,
            "description": a.description,
        }
        if (pid, a.slug) in existing:
            aid = existing[(pid, a.slug)]
            row = await session.get(Addon, aid)
            for k, v in values.items():
                setattr(row, k, v)
        else:
            row = Addon(**values)
            session.add(row)
            await session.flush()
            aid = row.id
        addon_id[(a.property, a.slug)] = aid

    # Ads ("auto" price text for property ads = lowest base rate, from data)
    min_rate: dict[str, int] = {}
    for r in data.rooms:
        min_rate[r.property] = min(min_rate.get(r.property, 10**12), rupees_to_paise(r.base_rate))
    ad_rows = []
    for ad in data.ads:
        price_text = ad.price_text
        if price_text == "auto":
            assert ad.target_property, f"ad {ad.slug}: auto price needs target_property"
            price_text = f"From {format_inr(min_rate[ad.target_property])} per night"
        aid = None
        if ad.addon:
            p_slug, a_slug = ad.addon.split("/", 1)
            aid = addon_id[(p_slug or None, a_slug)]
        ad_rows.append(
            {
                "slug": ad.slug,
                "kind": ad.kind,
                "title": ad.title,
                "body": ad.body,
                "price_text": price_text,
                "region": ad.region,
                "rules": ad.rules,
                "target_property_id": prop_id[ad.target_property] if ad.target_property else None,
                "addon_id": aid,
                "active": True,
            }
        )
    await _upsert(session, Ad, ad_rows, ["slug"], [c for c in ad_rows[0] if c != "slug"])

    # FAQs
    faq_rows = [
        {
            "slug": f.slug,
            "scope": "property" if f.property else "site",
            "property_id": prop_id[f.property] if f.property else None,
            "question": f.question,
            "answer": f.answer,
            "keywords": f.keywords,
        }
        for f in data.faqs
    ]
    await _upsert(session, Faq, faq_rows, ["slug"], [c for c in faq_rows[0] if c != "slug"])


def photo_urls(photos: dict) -> tuple[dict[str, dict], dict[tuple[str, str], list[str]]]:
    """photos.json -> ({prop_slug: {hero, gallery}}, {(prop_slug, room_slug): [urls]})."""
    props: dict[str, dict] = {}
    rooms: dict[tuple[str, str], list[str]] = {}
    for path in sorted(photos):
        slug, name = path.split("/", 1)
        url = f"/static/properties/{path}"
        entry = props.setdefault(slug, {"hero": None, "gallery": []})
        if name == "hero.webp":
            entry["hero"] = url
        elif name.startswith("photo-"):
            entry["gallery"].append(url)
        elif name.startswith("room-"):
            rooms.setdefault((slug, name[len("room-") : -len(".webp")]), []).append(url)
    return props, rooms


async def apply_photos(session: AsyncSession, data_dir: Path = DATA_DIR) -> int:
    path = data_dir / PHOTOS_FILE
    if not path.exists():
        return 0
    props, rooms = photo_urls(json.loads(path.read_text()))
    by_slug = {p.slug: p for p in (await session.scalars(select(Property))).all()}
    for slug, ph in props.items():
        if slug in by_slug:
            p = by_slug[slug]
            p.hero_photo = ph["hero"]
            p.photos = [u for u in [ph["hero"], *ph["gallery"]] if u]
    room_rows = (
        await session.execute(
            select(RoomType, Property.slug).join(Property, Property.id == RoomType.property_id)
        )
    ).all()
    for room, pslug in room_rows:
        room.photos = rooms.get((pslug, room.slug), [])
    return sum(len(v["gallery"]) + (1 if v["hero"] else 0) for v in props.values())


async def run_seed(
    sessionmaker: async_sessionmaker[AsyncSession], today: date | None = None
) -> dict:
    data, data_version = load_seed_data()
    async with sessionmaker() as session, session.begin():
        await seed_catalog(session, data, data_version)
        await apply_photos(session)
        inv = await refresh_inventory(session, today)
    return {"data_version": data_version, **inv}


async def _main() -> None:
    from app.db import dispose_engine, get_sessionmaker

    info = await run_seed(get_sessionmaker())
    await dispose_engine()
    print(f"seed ok · data_version={info['data_version']} · today(IST)={info['today']}")
    for p in info["planted"]:
        print(f"  planted sold-out: {p['property']}/{p['room']} on {', '.join(p['dates'])}")


if __name__ == "__main__":
    asyncio.run(_main())
