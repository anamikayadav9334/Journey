"""Deterministic next-action rules (section 7.4). Pure: no I/O, no LLM.

The planner picks *what* happens next; core/actions.py executes it with tools.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from rapidfuzz import fuzz, process, utils

from app.models.enums import POLICY_TOPICS
from app.schemas.trip import Issue, PresentedOption, TripState
from app.schemas.understand import Reference, UnderstandResult
from app.services.catalog import Catalog

BLOCKING_ISSUES = {
    "date_unclear", "date_needs_check_in", "past_dates", "check_out_not_after_check_in",
    "too_many_nights", "adults_out_of_range", "budget_invalid",
}  # fmt: skip
MONEY_COMPLAINT = re.compile(r"refund|money|charged|charge|paisa|paise|payment|overcharg|deduct")
NAME_MATCH_MIN = 80

POLICY_SYNONYMS = {
    "pets": ["pet", "pets", "dog", "dogs", "cat", "animal", "kutta"],
    "cancellation": ["cancel", "cancellation", "refund_policy"],
    "check_in_out": ["check_in", "check_out", "checkin", "checkout", "check_in_time",
                     "check_out_time", "arrival_time", "departure_time", "timings"],
    "children": ["children", "child", "kids", "kid", "baby", "infant"],
    "extra_bed": ["extra_bed", "extra_beds", "additional_bed"],
    "id_required": ["id", "id_required", "identity", "aadhaar", "passport", "documents"],
    "deposit": ["deposit", "security_deposit"],
    "payment": ["payment", "pay", "payment_methods"],
    "smoking": ["smoking", "smoke", "cigarette"],
    "parties": ["party", "parties", "events", "music"],
    "min_stay": ["min_stay", "minimum_stay", "minimum_nights", "one_night", "1_night"],
}  # fmt: skip


@dataclass
class Plan:
    next_action: str
    rule: str
    ask_slot: str | None = None
    params: dict = field(default_factory=dict)


def policy_topic(raw: str | None) -> str | None:
    if not raw:
        return None
    key = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    if key in POLICY_TOPICS:
        return key
    for topic, words in POLICY_SYNONYMS.items():
        if key in words or any(w in key.split("_") for w in words):
            return topic
    return None


def match_property(catalog: Catalog, name: str | None) -> int | None:
    if not name:
        return None
    names = {p.id: p.name for p in catalog.properties.values()}
    hit = process.extractOne(name, names, scorer=fuzz.WRatio, processor=utils.default_process)
    return hit[2] if hit and hit[1] >= NAME_MATCH_MIN else None


def match_room(catalog: Catalog, name: str | None, state: TripState) -> int | None:
    """A room named by the guest ("the Garden Suite", "Casa Azul pool villa").
    Prefers rooms in the guest's destination."""
    if not name:
        return None
    region = (state.destination.region or "").lower()
    labels = {}
    for r in catalog.rooms.values():
        p = catalog.properties[r.property_id]
        if region and p.region.lower() != region:
            continue
        labels[r.id] = f"{p.name} {r.name}"
    hit = (
        process.extractOne(name, labels, scorer=fuzz.WRatio, processor=utils.default_process)
        if labels
        else None
    )
    if hit and hit[1] >= NAME_MATCH_MIN:
        return hit[2]
    by_room = {rid: catalog.rooms[rid].name for rid in labels}
    hit = (
        process.extractOne(name, by_room, scorer=fuzz.WRatio, processor=utils.default_process)
        if by_room
        else None
    )
    return hit[2] if hit and hit[1] >= 90 else None


ORDINALS = {
    1: ["first", "1st", "pehla", "pehli", "option 1", "number 1", "option one"],
    2: ["second", "2nd", "option 2", "number 2", "option two"],
    3: ["third", "3rd", "teesra", "option 3"],
}


def resolve_reference(
    ref: Reference, options: list[PresentedOption], selected_room: int | None
) -> PresentedOption | None:
    if ref.type == "none" or not options:
        return None
    v = (ref.value or "").lower().strip()
    by_rank = {o.rank: o for o in options}
    if ref.type in ("ordinal", "anaphora"):
        if re.search(r"\b(other|dusra|doosra|doosri|another)\b", v):
            others = [o for o in options if o.room_type_id != selected_room]
            return others[0] if len(others) == 1 else None
        if re.search(r"\b(last|aakhri)\b", v):
            return by_rank[max(by_rank)]
        for rank, words in ORDINALS.items():
            if rank in by_rank and any(re.search(rf"\b{re.escape(w)}\b", v) for w in words):
                return by_rank[rank]
        if re.search(r"better|best|recommend|whichever|jo bhi|aap batao|you choose|you pick", v):
            return by_rank[min(by_rank)]
        if re.search(r"\b(that|this|it|wahi|yehi|same)\b", v):
            sel = [o for o in options if o.room_type_id == selected_room]
            return sel[0] if sel else None
        return None
    # named
    labels = {o.room_type_id: o.label for o in options}
    hit = process.extractOne(v, labels, scorer=fuzz.WRatio, processor=utils.default_process)
    if hit and hit[1] >= NAME_MATCH_MIN:
        return next(o for o in options if o.room_type_id == hit[2])
    return None


def quote_valid(state: TripState, now: datetime) -> bool:
    return state.quote is not None and state.quote.valid_until > now


def plan(
    ur: UnderstandResult,
    state: TripState,
    issues: list[Issue],
    *,
    catalog: Catalog,
    message: str,
    prev_frustrated: bool,
    now: datetime,
    has_image: bool = False,
    destination_changed: bool = False,
) -> Plan:
    intent = ur.intent
    codes = {i.code for i in issues}

    # 1 escalate
    money = bool(MONEY_COMPLAINT.search(message.lower()))
    if (
        ur.wants_human
        or intent == "human"
        or (ur.sentiment == "frustrated" and prev_frustrated)
        or (intent == "complaint" and money)
    ):
        reason = (
            "asked_for_human"
            if (ur.wants_human or intent == "human")
            else ("money_complaint" if intent == "complaint" else "frustrated_twice")
        )
        return Plan("escalate", "1_escalate", params={"reason": reason})

    # 2 image -> Phase 7 (identify_property_from_image)
    if has_image:
        return Plan("identify_image", "2_image")

    # 3 policy
    if intent == "ask_policy" and ur.detail_question:
        dq = ur.detail_question
        pid = match_property(catalog, dq.property_ref) if dq.property_ref != "current" else None
        if pid is not None:
            pids = [pid]
        elif state.selected.property_id:
            pids = [state.selected.property_id]
        else:
            pids = list(dict.fromkeys(o.property_id for o in state.last_presented_options))[:2]
        if not pids:
            return Plan("ask_which_property", "3_policy", params={"topic": dq.topic})
        return Plan(
            "answer_policy",
            "3_policy",
            params={"property_ids": pids, "topic": policy_topic(dq.topic) or dq.topic},
        )

    # 4 room detail
    if intent == "ask_detail" and ur.detail_question:
        dq = ur.detail_question
        room = state.selected.room_type_id
        pid = match_property(catalog, dq.property_ref) if dq.property_ref != "current" else None
        if pid is not None and (room is None or catalog.rooms[room].property_id != pid):
            opts = [o for o in state.last_presented_options if o.property_id == pid]
            room = opts[0].room_type_id if opts else catalog.properties[pid].room_ids[0]
        if room is None and state.last_presented_options:
            room = state.last_presented_options[0].room_type_id
        if room is None:
            return Plan("ask_which_property", "4_detail", params={"topic": dq.topic})
        return Plan("answer_detail", "4_detail", params={"room_type_id": room, "field": dq.topic})

    # 5 hold
    if intent == "confirm_hold":
        if state.hold and state.hold.status == "active":
            return Plan("hold_exists", "5_hold")
        if state.selected.room_type_id and quote_valid(state, now):
            return Plan("create_hold", "5_hold", params={"quote_id": state.quote.quote_id})
        if state.selected.room_type_id and not state.missing:
            return Plan("reprice", "5_hold", params={"then": "offer_hold"})

    # 6 references ("the other one", "second", "whichever is better", a name)
    if ur.reference.type == "named" and not state.missing:
        opt = resolve_reference(
            ur.reference, state.last_presented_options, state.selected.room_type_id
        )
        rid = opt.room_type_id if opt else match_room(catalog, ur.reference.value, state)
        if rid is not None:
            return Plan("select_option", "6_reference", params={"room_type_id": rid})
    if ur.reference.type in ("ordinal", "anaphora") and state.last_presented_options:
        opt = resolve_reference(
            ur.reference, state.last_presented_options, state.selected.room_type_id
        )
        if opt is None:
            return Plan("ask_which_option", "6_reference")
        better = bool(
            re.search(r"better|best|whichever|recommend|jo bhi", (ur.reference.value or "").lower())
        )
        return Plan(
            "select_option",
            "6_reference",
            params={"room_type_id": opt.room_type_id, "why_best": better},
        )

    # 7 cheaper
    if intent == "cheaper" and not state.missing:
        return Plan("cheaper", "7_cheaper")

    # 8 blocking validation problems, then missing slots (one question)
    blocking = [i for i in issues if i.code in BLOCKING_ISSUES]
    if blocking:
        return Plan("explain_issue", "10_issue", params={"codes": [i.code for i in blocking]})
    if state.missing:
        return Plan(
            "ask_slot",
            "8_missing_slot",
            ask_slot=state.missing[0],
            params={"greet": intent == "greeting", "off_topic": intent == "off_topic"},
        )

    # 10 capacity / min-stay against the selected room
    if "capacity_exceeded" in codes:
        return Plan("explain_capacity", "10_issue")

    if intent == "pay":
        return Plan("pay_link", "pay")
    if intent == "off_topic":
        return Plan("off_topic", "off_topic")
    if intent == "thanks":
        return Plan("small_talk", "thanks")

    # 9 enough info: re-price the selection after a change, else search + recommend
    if (
        state.selected.room_type_id
        and not destination_changed
        and state.quote is None
        and state.stage in ("recommend", "quote")
        and intent not in ("search",)
    ):
        return Plan("reprice", "9_reprice")
    if (
        state.selected.room_type_id
        and quote_valid(state, now)
        and intent
        in (
            "greeting",
            "faq",
            "other",
            "compare",
        )
    ):
        return Plan("present_quote", "9_quote")
    return Plan("recommend", "9_search")
