"""Conversation state (section 8.1) and the LLM-facing change types (section 7.3)."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Stage = Literal["discover", "recommend", "quote", "hold", "paid", "human"]
Language = Literal["en", "hinglish"]


class Destination(BaseModel):
    region: str | None = None  # "North Goa"
    area: str | None = None  # "Anjuna"


class Guests(BaseModel):
    adults: int | None = None
    children: int = 0
    children_ages: list[int] = Field(default_factory=list)


class Budget(BaseModel):
    max_per_night_paise: int | None = None
    flexible: bool = False


class Selected(BaseModel):
    property_id: int | None = None
    room_type_id: int | None = None


class PresentedOption(BaseModel):
    rank: int
    property_id: int
    room_type_id: int
    label: str


class QuoteRef(BaseModel):
    quote_id: str
    total_paise: int
    breakdown: dict[str, Any]
    valid_until: datetime


class HoldRef(BaseModel):
    hold_id: str
    status: str
    expires_at: datetime


class TripState(BaseModel):
    destination: Destination = Field(default_factory=Destination)
    check_in: date | None = None
    check_out: date | None = None
    date_text: str | None = None
    dates_confirmed: bool = False
    nights: int | None = None  # derived
    guests: Guests = Field(default_factory=Guests)
    budget: Budget = Field(default_factory=Budget)
    room_prefs: list[str] = Field(default_factory=list)
    amenities_required: list[str] = Field(default_factory=list)
    amenities_nice: list[str] = Field(default_factory=list)
    special_requests: list[str] = Field(default_factory=list)
    addons: list[str] = Field(default_factory=list)  # add-on slugs for the quote (e.g. breakfast)
    selected: Selected = Field(default_factory=Selected)
    last_presented_options: list[PresentedOption] = Field(default_factory=list)
    quote: QuoteRef | None = None
    hold: HoldRef | None = None
    language: Language = "en"
    stage: Stage = "discover"
    missing: list[str] = Field(default_factory=list)  # derived
    version: int = 0


class Delta(BaseModel):
    op: Literal["set", "add", "remove", "clear"]
    path: str
    value: Any = None


class DateExpression(BaseModel):
    kind: Literal["range", "check_in", "check_out", "extend", "shorten"]
    text: str
    nights_delta: int | None = None


class Issue(BaseModel):
    """A problem for the planner to handle (never a crash). `code` is stable."""

    code: str
    detail: dict[str, Any] = Field(default_factory=dict)
