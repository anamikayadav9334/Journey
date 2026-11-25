"""Pure pricing engine (section 11). No I/O. All money is integer paise.

Rounding: each night and the tax are rounded half-up to the whole rupee, so every
amount a guest sees is a whole-rupee figure.
"""

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from math import ceil

from app.core.dates import nights as nights_between

ADDON_UNITS = ("per_stay", "per_night", "per_person_per_night", "per_vehicle")
FREE_CHILD_UNDER = 6  # children under 6 don't pay per-person add-ons (spec 11.2)


class PricingError(ValueError):
    pass


@dataclass(frozen=True)
class RateRuleInput:
    kind: str  # "weekend" | "season"
    pct_change: Decimal
    start_md: str | None = None  # "MM-DD"
    end_md: str | None = None
    weekdays: tuple[int, ...] | None = None  # Mon=0; weekend nights are Fri(4)/Sat(5)


@dataclass(frozen=True)
class AddonInput:
    slug: str
    name: str
    unit: str
    price_paise: int
    vehicle_capacity: int | None = None


@dataclass(frozen=True)
class GuestCount:
    adults: int
    children_ages: tuple[int, ...] = ()
    children: int | None = None  # if more children than known ages, unknown ages pay

    @property
    def n_children(self) -> int:
        return max(self.children or 0, len(self.children_ages))

    @property
    def total(self) -> int:
        return self.adults + self.n_children

    @property
    def paying_persons(self) -> int:
        known_free = sum(1 for a in self.children_ages if a < FREE_CHILD_UNDER)
        return self.total - known_free


@dataclass
class NightLine:
    date: str
    rate_paise: int
    rules: list[str] = field(default_factory=list)


@dataclass
class AddonLine:
    slug: str
    name: str
    unit: str
    unit_price_paise: int
    quantity: int
    amount_paise: int


@dataclass
class PriceBreakdown:
    nights: list[NightLine]
    units: int
    rooms_paise: int
    addons: list[AddonLine]
    addons_paise: int
    subtotal_paise: int
    tax_rate_pct: str
    tax_paise: int
    total_paise: int

    @property
    def n_nights(self) -> int:
        return len(self.nights)

    def to_dict(self) -> dict:
        return asdict(self)


def round_rupee(paise: Decimal) -> int:
    """Half-up to the nearest whole rupee, returned in paise."""
    return int((paise / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * 100


def _md(d: date) -> str:
    return d.strftime("%m-%d")


def rule_applies(rule: RateRuleInput, night: date) -> bool:
    if rule.kind == "weekend":
        return night.weekday() in (rule.weekdays or ())
    if rule.kind == "season":
        if not (rule.start_md and rule.end_md):
            raise PricingError("season rule without a window")
        md = _md(night)
        if rule.start_md <= rule.end_md:
            return rule.start_md <= md <= rule.end_md
        return md >= rule.start_md or md <= rule.end_md  # wraps year end
    raise PricingError(f"unknown rate rule kind: {rule.kind}")


def nightly_rate(
    base_rate_paise: int, rules: list[RateRuleInput], night: date
) -> tuple[int, list[str]]:
    rate = Decimal(base_rate_paise)
    applied = []
    for r in rules:
        if rule_applies(r, night):
            rate *= 1 + Decimal(r.pct_change) / 100
            applied.append(f"{r.kind} {Decimal(r.pct_change):+g}%")
    return round_rupee(rate), applied


def addon_quantity(addon: AddonInput, guests: GuestCount, n_nights: int) -> int:
    match addon.unit:
        case "per_stay":
            return 1
        case "per_night":
            return n_nights
        case "per_person_per_night":
            return guests.paying_persons * n_nights
        case "per_vehicle":
            if not addon.vehicle_capacity or addon.vehicle_capacity < 1:
                raise PricingError(f"{addon.slug}: per_vehicle add-on needs vehicle_capacity")
            return ceil(guests.total / addon.vehicle_capacity)
        case _:
            raise PricingError(f"{addon.slug}: unknown add-on unit {addon.unit!r}")


def calculate_price(
    *,
    base_rate_paise: int,
    rules: list[RateRuleInput],
    check_in: date,
    check_out: date,
    guests: GuestCount,
    addons: list[AddonInput],
    tax_rate_pct: Decimal | int | str,
    units: int = 1,
) -> PriceBreakdown:
    if check_out <= check_in:
        raise PricingError("check_out must be after check_in")
    if guests.adults < 1:
        raise PricingError("at least one adult")
    if units < 1:
        raise PricingError("units must be >= 1")
    if base_rate_paise <= 0:
        raise PricingError("base rate must be positive")

    lines = []
    for d in nights_between(check_in, check_out):
        rate, applied = nightly_rate(base_rate_paise, rules, d)
        lines.append(NightLine(date=d.isoformat(), rate_paise=rate, rules=applied))
    rooms = sum(n.rate_paise for n in lines) * units

    addon_lines = []
    for a in addons:
        qty = addon_quantity(a, guests, len(lines))
        addon_lines.append(
            AddonLine(a.slug, a.name, a.unit, a.price_paise, qty, a.price_paise * qty)
        )
    addons_total = sum(a.amount_paise for a in addon_lines)

    subtotal = rooms + addons_total
    pct = Decimal(str(tax_rate_pct))
    tax = round_rupee(Decimal(subtotal) * pct / 100)
    return PriceBreakdown(
        nights=lines,
        units=units,
        rooms_paise=rooms,
        addons=addon_lines,
        addons_paise=addons_total,
        subtotal_paise=subtotal,
        tax_rate_pct=f"{pct:g}",
        tax_paise=tax,
        total_paise=subtotal + tax,
    )
