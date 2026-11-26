"""Typed tool I/O (section 10). Every tool returns ToolResult: {ok, data} | {ok, error}."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

ToolErrorCode = Literal["NOT_FOUND", "VALIDATION", "SOLD_OUT", "TIMEOUT", "INTERNAL"]


class ToolError(BaseModel):
    code: ToolErrorCode
    message: str


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] | None = None
    error: ToolError | None = None


class _Dates(BaseModel):
    check_in: date
    check_out: date

    @model_validator(mode="after")
    def order(self):
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        return self


# 1 ---------------------------------------------------------------- search_properties
class SearchPropertiesIn(BaseModel):
    region: str | None = None
    area: str | None = None
    adults: int = Field(ge=1, le=12)
    children: int = Field(default=0, ge=0)
    amenities_required: list[str] = Field(default_factory=list)
    budget_max_paise: int | None = Field(default=None, gt=0)
    check_in: date | None = None  # optional: for a date-aware nightly estimate
    check_out: date | None = None
    units: int = Field(default=1, ge=1, le=2)


# 2 ---------------------------------------------------------------- check_availability
class CheckAvailabilityIn(_Dates):
    room_type_ids: list[int] = Field(min_length=1, max_length=50)
    units: int = Field(default=1, ge=1, le=2)


# 3 ---------------------------------------------------------------- get_room_details
class GetRoomDetailsIn(BaseModel):
    room_type_id: int
    fields: list[str] | None = None  # specific questions, e.g. ["pool_heating"]


# 4 ---------------------------------------------------------------- calculate_price
class CalculatePriceIn(_Dates):
    session_id: uuid.UUID
    room_type_id: int
    adults: int = Field(ge=1, le=12)
    children: int = Field(default=0, ge=0)
    children_ages: list[int] = Field(default_factory=list)
    addon_slugs: list[str] = Field(default_factory=list)
    units: int = Field(default=1, ge=1, le=2)


# 5 ---------------------------------------------------------------- get_policy
class GetPolicyIn(BaseModel):
    property_id: int
    topic: str


# 6 ---------------------------------------------------------------- create_booking_hold
class CreateBookingHoldIn(BaseModel):
    session_id: uuid.UUID
    quote_id: uuid.UUID
    idempotency_key: str = Field(min_length=8, max_length=128)


class HoldOut(BaseModel):
    hold_id: str
    status: Literal["active", "expired", "paid", "cancelled"]
    expires_at: datetime
    reused: bool = False


# 7 ---------------------------------------------------------------- identify_property_from_image
class IdentifyImageIn(BaseModel):
    session_id: uuid.UUID
    image_id: uuid.UUID


class EscalateIn(BaseModel):
    session_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=64)
    summary: dict[str, Any] = Field(default_factory=dict)
