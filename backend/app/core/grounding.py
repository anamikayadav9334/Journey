"""Grounding check on the full reply (section 13). Returns violations; empty = pass.

Conservative by design: if the reply states something we can't trace to FACTS,
it is blocked (regenerated once, then replaced by a template).
"""

import json
import re
from dataclasses import dataclass
from typing import Any

from app.services.catalog import Catalog

MONEY = re.compile(
    r"(?:₹|\brs\.?|\binr)\s?(\d[\d,]*(?:\.\d+)?)|\b(\d+(?:\.\d+)?)\s?k\b", re.IGNORECASE
)
AVAILABILITY = re.compile(r"\b(available|availability|sold out|fully booked|booked out)\b", re.I)
AVAILABILITY_FACTS = {"availability_checked", "sold_out", "option", "quote", "alternative", "hold"}
POLICY_PATTERNS = {
    "pets": r"\b(pets?|dogs?|cats?)\b",
    "cancellation": r"\bcancel",
    "deposit": r"\bdeposit\b",
    "id_required": r"\b(ID|photo ID|identity proof|aadhaar|passport)\b",
    "smoking": r"\bsmok",
    "parties": r"\bpart(y|ies)\b",
    "check_in_out": r"\b\d{1,2}(:\d\d)?\s?(am|pm)\b",
    "min_stay": r"\bminimum (of )?\d+ nights?|\bmin(imum)? stay\b",
}
COUNT = re.compile(
    r"\b(?:sleeps|for|up to|upto|fits)\s+(\d+)\b|\b(\d+)\s+(?:guests|people|persons|adults|"
    r"travellers|travelers|log)\b",
    re.IGNORECASE,
)
COUNT_KEYS = {"sleeps", "guests", "total_guests", "adults", "children", "capacity", "units"}


@dataclass
class Violation:
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.rule}: {self.detail}"


def parse_amount(m: re.Match) -> int | None:
    """Matched money text -> paise."""
    if m.group(1):
        try:
            return int(round(float(m.group(1).replace(",", "")) * 100))
        except ValueError:
            return None
    return int(round(float(m.group(2)) * 1000 * 100))  # "20k"


def _walk(obj: Any):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def allowed_amounts(facts: list[dict]) -> set[int]:
    out: set[int] = set()
    for k, v in _walk(facts):
        if (
            isinstance(v, int)
            and not isinstance(v, bool)
            and isinstance(k, str)
            and k.endswith("_paise")
        ):
            out.add(v)
        elif isinstance(v, str):
            for m in MONEY.finditer(v):
                amt = parse_amount(m)
                if amt is not None:
                    out.add(amt)
    return out


def allowed_counts(facts: list[dict]) -> set[int]:
    out = set()
    for k, v in _walk(facts):
        if k in COUNT_KEYS and isinstance(v, int) and not isinstance(v, bool):
            out.add(v)
    return out


def check(
    text: str,
    facts: list[dict],
    catalog: Catalog,
    amenity_vocab: list[str],
    sponsored_titles: list[str] | None = None,
) -> list[Violation]:
    v: list[Violation] = []
    facts_blob = json.dumps(facts, ensure_ascii=False).lower()
    types = {f["type"] for f in facts}
    lower = text.lower()

    # 1 money
    allowed = allowed_amounts(facts)
    for m in MONEY.finditer(text):
        amt = parse_amount(m)
        if amt is not None and amt not in allowed:
            v.append(Violation("money", m.group(0).strip()))

    # 2 names (catalog property / room names must be in this turn's FACTS)
    names = {p.name for p in catalog.properties.values()} | {r.name for r in catalog.rooms.values()}
    for name in sorted(names, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name.lower())}\b", lower) and name.lower() not in facts_blob:
            v.append(Violation("name", name))

    # 3 amenities
    for a in amenity_vocab:
        phrase = a.replace("_", " ")
        if phrase == "ac":  # too ambiguous to police by regex ("ac" inside words, "AC" casing)
            continue
        if re.search(rf"\b{re.escape(phrase)}\b", lower) and phrase not in facts_blob:
            v.append(Violation("amenity", phrase))

    # 4 availability words (about rooms/dates, not "that detail isn't available")
    if not (types & AVAILABILITY_FACTS):
        for m in AVAILABILITY.finditer(text):
            before = lower[max(0, m.start() - 40) : m.start()]
            if re.search(r"detail|information|info\b|data|answer", before):
                continue
            v.append(Violation("availability", m.group(0)))
            break

    # 5 policy statements
    policy_topics = {f.get("topic") for f in facts if f["type"] == "policy"}
    if "min_stay" in types:
        policy_topics.add("min_stay")
    for topic, pat in POLICY_PATTERNS.items():
        if (
            re.search(pat, text, re.IGNORECASE)
            and topic not in policy_topics
            and "faq" not in types
        ):
            if topic == "check_in_out" and "hold" in types:
                continue  # "held until 6:30 PM" is a hold fact, not a policy
            v.append(Violation("policy", topic))

    # 6 counts
    counts = allowed_counts(facts)
    for m in COUNT.finditer(text):
        n = int(m.group(1) or m.group(2))
        after = lower[m.end() : m.end() + 10]
        if n in counts or re.match(
            r"\s*(more\s+)?(nights?|hours?|hrs?|days?|minutes?|mins?|%)", after
        ):
            continue
        v.append(Violation("count", m.group(0)))

    # 7 sponsored
    for title in sponsored_titles or []:
        if title.lower() in lower:
            v.append(Violation("sponsored", title))
    return v
