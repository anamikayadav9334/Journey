"""Catalog tables (section 9). Money is integer paise (D10)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import AddonUnit, AdKind, FaqScope, PolicyTopic, RateRuleKind

TextArray = ARRAY(Text)
EMPTY_ARRAY = text("'{}'")


class Property(Base):
    __tablename__ = "properties"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(Text)
    region: Mapped[str] = mapped_column(Text, index=True)
    area: Mapped[str] = mapped_column(Text)
    city: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    tags: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    amenities: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    hero_photo: Mapped[str | None] = mapped_column(Text)
    photos: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    data_version: Mapped[str] = mapped_column(String(64), server_default="")


class RoomType(Base):
    __tablename__ = "room_types"
    __table_args__ = (
        UniqueConstraint("property_id", "slug", name="uq_room_types_property_slug"),
        CheckConstraint("base_rate_paise > 0", name="rate_positive"),
        CheckConstraint("capacity_adults >= 1 AND capacity_total >= capacity_adults", name="cap"),
        CheckConstraint("units_total >= 1", name="units_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"))
    slug: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    capacity_adults: Mapped[int] = mapped_column(SmallInteger)
    capacity_total: Mapped[int] = mapped_column(SmallInteger)
    bedrooms: Mapped[int] = mapped_column(SmallInteger)
    beds: Mapped[str] = mapped_column(Text)
    amenities: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    unknown_fields: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    photos: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    base_rate_paise: Mapped[int] = mapped_column(BigInteger)
    units_total: Mapped[int] = mapped_column(SmallInteger)


class RateRule(Base):
    __tablename__ = "rate_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_type_id: Mapped[int] = mapped_column(
        ForeignKey("room_types.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(RateRuleKind)
    start_md: Mapped[str | None] = mapped_column(String(5))  # "MM-DD" (season)
    end_md: Mapped[str | None] = mapped_column(String(5))  # inclusive, may wrap year end
    weekdays: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger))  # Mon=0 (weekend)
    pct_change: Mapped[Decimal] = mapped_column(Numeric(6, 2))


class MinStayRule(Base):
    """Owner-approved addition: minimum nights by check-in weekday (Udaipur Fri/Sat = 2)."""

    __tablename__ = "min_stay_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    checkin_weekdays: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger))  # Mon=0
    min_nights: Mapped[int] = mapped_column(SmallInteger)


class Inventory(Base):
    __tablename__ = "inventory"
    __table_args__ = (
        CheckConstraint("units_held + units_booked <= units_total", name="no_overbook"),
        CheckConstraint("units_held >= 0 AND units_booked >= 0", name="non_negative"),
        Index("ix_inventory_date", "date"),
    )

    room_type_id: Mapped[int] = mapped_column(
        ForeignKey("room_types.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    units_total: Mapped[int] = mapped_column(SmallInteger)
    units_held: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    units_booked: Mapped[int] = mapped_column(SmallInteger, server_default="0")


class Policy(Base):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("property_id", "topic", name="uq_policies_property_topic"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"))
    topic: Mapped[str] = mapped_column(PolicyTopic)
    text: Mapped[str] = mapped_column(Text)


class Addon(Base):
    __tablename__ = "addons"
    __table_args__ = (
        # property_id NULL = global; slug unique per property (globals share key 0).
        Index(
            "uq_addons_property_slug",
            func.coalesce(text("property_id"), 0),
            "slug",
            unique=True,
        ),
        CheckConstraint("price_paise > 0", name="price_positive"),
        CheckConstraint(
            "unit <> 'per_vehicle' OR vehicle_capacity >= 1", name="vehicle_capacity_required"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int | None] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"))
    slug: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(AddonUnit)
    price_paise: Mapped[int] = mapped_column(BigInteger)
    vehicle_capacity: Mapped[int | None] = mapped_column(SmallInteger)
    tags: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    description: Mapped[str] = mapped_column(Text)


class Ad(Base):
    __tablename__ = "ads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)  # for idempotent seeding
    kind: Mapped[str] = mapped_column(AdKind)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    price_text: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(Text)
    rules: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    target_property_id: Mapped[int | None] = mapped_column(
        ForeignKey("properties.id", ondelete="SET NULL")
    )
    addon_id: Mapped[int | None] = mapped_column(ForeignKey("addons.id", ondelete="SET NULL"))
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Faq(Base):
    __tablename__ = "faqs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)  # for idempotent seeding
    scope: Mapped[str] = mapped_column(FaqScope)
    property_id: Mapped[int | None] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    keywords: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
