"""Sponsored panel (section 16) + contextual upsell. Pure code, no LLM (D1, D7).

Ads: each ad's `rules` JSON must all match the TripState. Max 3; never an ad for a property
the guest was already recommended; the same ad on at most 3 turns. Ads never touch ranking
and never appear in reply text (grounding rule 7).

Upsell (owner decision, Phase 9): after a quote, 1-2 real add-ons that fit the trip and
aren't chosen yet, with their real unit price. "Add to trip" -> add_addon action -> re-price.
"""

import re
from typing import Any

from app.core.money import format_inr
from app.schemas.trip import TripState
from app.services.catalog import AddonC, Catalog

MAX_ADS = 3
MAX_TURNS_PER_AD = 3
MAX_UPSELLS = 2
KNOWN_RULES = {"region", "region_in", "min_guests", "stage_in", "budget_band"}
CELEBRATION = re.compile(r"anniversar|birthday|honeymoon|celebrat|surprise|proposal", re.I)
UNIT_TEXT = {
    "per_stay": "per stay",
    "per_night": "per night",
    "per_person_per_night": "per person per night",
    "per_vehicle": "per vehicle",
}


def trip_region(state: TripState, catalog: Catalog) -> str | None:
    if state.destination.region:
        return state.destination.region
    pid = state.selected.property_id
    if pid is None and state.selected.room_type_id in catalog.rooms:
        pid = catalog.rooms[state.selected.room_type_id].property_id
    return catalog.properties[pid].region if pid in catalog.properties else None


def budget_band(state: TripState) -> str | None:
    cap = state.budget.max_per_night_paise
    if cap is None:
        return None
    if cap < 8_000_00:
        return "low"
    return "mid" if cap < 20_000_00 else "high"


def guests_total(state: TripState) -> int:
    return (state.guests.adults or 0) + (state.guests.children or 0)


def match_rules(rules: dict[str, Any], state: TripState, catalog: Catalog) -> str | None:
    """All rules must hold. Returns the reason shown on the card, or None if no match."""
    if not rules or set(rules) - KNOWN_RULES:
        return None  # unknown rule: never show (fail closed)
    region = trip_region(state, catalog)
    if "region" in rules and region != rules["region"]:
        return None
    if "region_in" in rules and region not in rules["region_in"]:
        return None
    if "min_guests" in rules and guests_total(state) < int(rules["min_guests"]):
        return None
    if "stage_in" in rules and state.stage not in rules["stage_in"]:
        return None
    if "budget_band" in rules and budget_band(state) != rules["budget_band"]:
        return None
    if region and ("region" in rules or "region_in" in rules):
        return f"because you're in {region}"
    if "min_guests" in rules:
        return f"for groups of {rules['min_guests']}+"
    if "budget_band" in rules:
        return "fits your budget"
    return "for your trip"


def recommended_property_ids(state: TripState) -> set[int]:
    ids = {o.property_id for o in state.last_presented_options}
    if state.selected.property_id is not None:
        ids.add(state.selected.property_id)
    return ids


def select_ads(
    catalog: Catalog, state: TripState, shown_turns: dict[str, int]
) -> list[dict[str, Any]]:
    """shown_turns: slug -> turns this session already showed it (from ad_shown events)."""
    if state.stage == "human":
        return []
    skip_props = recommended_property_ids(state)
    out = []
    for ad in catalog.ads:
        if shown_turns.get(ad.slug, 0) >= MAX_TURNS_PER_AD:
            continue
        if ad.target_property_id is not None and ad.target_property_id in skip_props:
            continue
        reason = match_rules(ad.rules, state, catalog)
        if reason is None:
            continue
        prop = catalog.properties.get(ad.target_property_id) if ad.target_property_id else None
        out.append(
            {
                "id": ad.id,
                "slug": ad.slug,
                "rule_id": ad.slug,
                "kind": ad.kind,
                "title": ad.title,
                "body": ad.body,
                "price_text": ad.price_text,
                "reason": reason,
                "sponsored": True,
                "photo_url": prop.hero_photo if prop else None,
                "link": f"/property/{prop.slug}" if prop else None,
                "action": None,
            }
        )
        if len(out) == MAX_ADS:
            break
    return out


def _upsell_order(a: AddonC, state: TripState) -> int | None:
    """Lower = more relevant. None = don't suggest."""
    wants_celebration = any(CELEBRATION.search(r) for r in state.special_requests)
    if a.slug == "anniversary-decor":
        return 0 if wants_celebration else None
    order = {"breakfast": 1, "airport-pickup": 2, "private-chef-dinner": 3, "late-checkout": 4}
    return order.get(a.slug)


def select_upsells(catalog: Catalog, state: TripState) -> list[dict[str, Any]]:
    """Only while a quote is open (before a hold fixes the price)."""
    if state.stage != "quote" or not state.quote or state.hold:
        return []
    room = catalog.rooms.get(state.selected.room_type_id)
    if room is None:
        return []
    ranked = []
    for a in catalog.addons_for(room):
        if a.slug in state.addons:
            continue
        rank = _upsell_order(a, state)
        if rank is not None:
            ranked.append((rank, a))
    ranked.sort(key=lambda x: x[0])
    return [
        {
            "id": None,
            "slug": a.slug,
            "rule_id": None,
            "kind": "upsell",
            "title": a.name,
            "body": a.description,
            "price_text": f"{format_inr(a.price_paise)} {UNIT_TEXT.get(a.unit, a.unit)}",
            "reason": "Add to your stay",
            "sponsored": False,
            "photo_url": None,
            "link": None,
            "action": {"label": "Add to trip", "action": "add_addon", "payload": {"slug": a.slug}},
        }
        for _, a in ranked[:MAX_UPSELLS]
    ]


def panel(catalog: Catalog, state: TripState, shown_turns: dict[str, int]) -> list[dict[str, Any]]:
    """Upsells first (they act on the quote), then sponsored ads."""
    return select_upsells(catalog, state) + select_ads(catalog, state, shown_turns)
