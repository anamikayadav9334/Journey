"""Filter + score + relaxation (sections 7.5, 10). Pure; tools feed it catalog data.

score = amenity match (0.4) + budget fit (0.4) + preference match (0.2).
Over-budget options never rank normally: they only appear through the budget
relaxation step, and are labelled.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from math import ceil

W_AMENITY, W_BUDGET, W_PREF = 0.4, 0.4, 0.2
BUDGET_RELAX_PCT = 15

RELAXATION_ORDER = (
    "dates_shift",  # ±1 day, same nights
    "nearby_area",  # area -> region, then region -> city
    "budget_plus_15",
    "split_rooms",  # two units of one room type, same property
    "other_room_type",  # different room at the same property
)


@dataclass(frozen=True)
class Candidate:
    property_id: int
    property_name: str
    region: str
    area: str
    city: str
    room_type_id: int
    room_name: str
    capacity_adults: int
    capacity_total: int
    bedrooms: int
    amenities: frozenset[str]  # room ∪ property amenities
    tags: frozenset[str]  # property tags
    nightly_paise: int  # average nightly price for the requested dates (from pricing)
    available: bool | None = None  # None = not checked yet
    units_free: int | None = None


@dataclass(frozen=True)
class Criteria:
    region: str | None = None
    area: str | None = None
    city: str | None = None  # used by the nearby_area relaxation
    adults: int = 1
    children: int = 0
    amenities_required: frozenset[str] = frozenset()
    amenities_nice: frozenset[str] = frozenset()
    room_prefs: frozenset[str] = frozenset()
    budget_max_paise: int | None = None
    units: int = 1
    property_id: int | None = None  # restrict to one property
    exclude_room_type_ids: frozenset[int] = frozenset()

    @property
    def guests(self) -> int:
        return self.adults + self.children


@dataclass
class Ranked:
    candidate: Candidate
    score: float
    components: dict[str, float]
    over_budget: bool = False
    relaxed: list[str] = field(default_factory=list)  # labels shown to the guest


def hard_filter_failures(c: Candidate, crit: Criteria, *, allow_over_budget=False) -> list[str]:
    fails = []
    if crit.property_id is not None and c.property_id != crit.property_id:
        fails.append("property")
    if c.room_type_id in crit.exclude_room_type_ids:
        fails.append("excluded")
    if crit.area and c.area.lower() != crit.area.lower():
        fails.append("area")
    if crit.region and c.region.lower() != crit.region.lower():
        fails.append("region")
    if crit.city and not (crit.region or crit.area) and c.city.lower() != crit.city.lower():
        fails.append("city")
    per_unit = ceil(crit.guests / crit.units)
    per_unit_adults = ceil(crit.adults / crit.units)
    if per_unit > c.capacity_total or per_unit_adults > c.capacity_adults:
        fails.append("capacity")
    if c.available is False or (c.units_free is not None and c.units_free < crit.units):
        fails.append("availability")
    if not crit.amenities_required <= c.amenities:
        fails.append("amenities")
    if (
        not allow_over_budget
        and crit.budget_max_paise is not None
        and c.nightly_paise > crit.budget_max_paise
    ):
        fails.append("budget")
    return fails


def pref_matches(pref: str, c: Candidate) -> bool:
    if pref == "two_bedrooms":
        return c.bedrooms >= 2
    if pref == "private":  # private pool or a whole villa
        return "private_pool" in c.amenities or "villa" in c.tags
    return pref in c.amenities or pref in c.tags


def score(c: Candidate, crit: Criteria) -> tuple[float, dict[str, float]]:
    nice = crit.amenities_nice
    amenity = len(nice & c.amenities) / len(nice) if nice else 1.0
    b = crit.budget_max_paise
    if b is None:
        budget = 1.0
    elif c.nightly_paise <= b:
        budget = 0.6 + 0.4 * (1 - c.nightly_paise / b)  # within budget; cheaper slightly better
    else:
        budget = 0.0
    prefs = crit.room_prefs
    pref = sum(pref_matches(p, c) for p in prefs) / len(prefs) if prefs else 1.0
    total = W_AMENITY * amenity + W_BUDGET * budget + W_PREF * pref
    return round(total, 4), {
        "amenity": round(amenity, 4),
        "budget": round(budget, 4),
        "preference": round(pref, 4),
    }


def rank(
    candidates: list[Candidate], crit: Criteria, *, allow_over_budget: bool = False
) -> list[Ranked]:
    out = []
    for c in candidates:
        if hard_filter_failures(c, crit, allow_over_budget=allow_over_budget):
            continue
        s, comp = score(c, crit)
        over = crit.budget_max_paise is not None and c.nightly_paise > crit.budget_max_paise
        out.append(Ranked(c, s, comp, over_budget=over))
    out.sort(key=lambda r: (-r.score, r.candidate.nightly_paise, r.candidate.room_type_id))
    return out


def cheaper(ranked: list[Ranked], than_paise: int) -> list[Ranked]:
    """Options strictly cheaper than the current one, cheapest first (constraints kept)."""
    out = [r for r in ranked if r.candidate.nightly_paise < than_paise]
    return sorted(out, key=lambda r: (r.candidate.nightly_paise, -r.score))


# ---------------------------------------------------------------- relaxation (7.5)


@dataclass(frozen=True)
class RelaxStep:
    name: str
    label: str  # what changed, told to the guest
    criteria: Criteria
    check_in: date
    check_out: date
    allow_over_budget: bool = False


def relaxation_steps(
    crit: Criteria,
    check_in: date,
    check_out: date,
    *,
    today: date,
    selected_property: int | None,
    selected_room: int | None = None,
) -> list[RelaxStep]:
    """Ordered single-constraint relaxations. Caller re-checks availability for each and stops
    at the first that yields results (dates/units need fresh availability data)."""
    steps: list[RelaxStep] = []

    for shift in (-1, 1):
        ci, co = check_in + timedelta(days=shift), check_out + timedelta(days=shift)
        if ci >= today:
            word = "earlier" if shift < 0 else "later"
            steps.append(RelaxStep("dates_shift", f"dates moved one day {word}", crit, ci, co))

    if crit.area:
        steps.append(
            RelaxStep(
                "nearby_area",
                f"looked beyond {crit.area} across {crit.region or 'the region'}",
                replace(crit, area=None),
                check_in,
                check_out,
            )
        )
    elif crit.region and crit.city:
        steps.append(
            RelaxStep(
                "nearby_area",
                f"looked beyond {crit.region} across {crit.city}",
                replace(crit, region=None),
                check_in,
                check_out,
            )
        )

    if crit.budget_max_paise is not None:
        raised = crit.budget_max_paise * (100 + BUDGET_RELAX_PCT) // 100
        steps.append(
            RelaxStep(
                "budget_plus_15",
                f"budget raised by {BUDGET_RELAX_PCT}%",
                replace(crit, budget_max_paise=raised),
                check_in,
                check_out,
                allow_over_budget=False,
            )
        )

    if selected_property is not None and crit.guests > 1 and crit.units == 1:
        steps.append(
            RelaxStep(
                "split_rooms",
                "split across two rooms",
                replace(crit, units=2, property_id=selected_property),
                check_in,
                check_out,
            )
        )

    if selected_property is not None:
        steps.append(
            RelaxStep(
                "other_room_type",
                "a different room type at the same property",
                replace(
                    crit,
                    property_id=selected_property,
                    exclude_room_type_ids=crit.exclude_room_type_ids
                    | ({selected_room} if selected_room is not None else set()),
                ),
                check_in,
                check_out,
            )
        )
    return steps
