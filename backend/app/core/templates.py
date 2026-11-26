"""Fallback replies built only from FACTS (used when the LLM is down, busy, degraded,
or when a generated reply fails grounding twice). Always grounded by construction."""

from app.core.facts import Facts

SLOT_Q = {
    "en": {
        "destination": "Where would you like to go? We have stays in {options}.",
        "dates": "Which dates are you thinking of?",
        "guests": "How many guests will be travelling?",
    },
    "hinglish": {
        "destination": "Aap kahan jaana chahenge? Hamare paas {options} mein stays hain.",
        "dates": "Kaunsi dates soch rahe hain?",
        "guests": "Kitne log travel kar rahe hain?",
    },
}
ISSUE_TEXT = {
    "past_dates": "Those dates are in the past. Which dates would you like instead?",
    "check_out_not_after_check_in": "Check-out needs to be after check-in. Which dates work?",
    "too_many_nights": "I can book up to 14 nights at a time. Could you shorten the stay?",
    "date_unclear": "I didn't quite catch the dates. Could you tell me the check-in and check-out?",
    "date_needs_check_in": "Sure, from which date would you like to check in?",
    "adults_out_of_range": "I can book for 1 to 12 adults. How many will be travelling?",
    "budget_invalid": "Could you share your budget per night in rupees?",
}
FIXED = {
    "busy": "I'm a little busy right now. Could you send that again in a few seconds?",
    "timeout": "Sorry, that took too long. Can you try again?",
    "clarify": "Sorry, I didn't quite get that. Could you say it another way?",
    "escalate": "I've asked our team to join. Usually within 2 minutes.",
    "escalate_failed": "Sorry, I couldn't reach our team just now. Please try again in a moment.",
    "off_topic": "I can only help with stays at our properties. Shall we plan a trip?",
    "small_talk": "You're welcome! Anything else for your trip?",
    "no_discount": "Sorry, our prices are fixed and there are no discounts or offers.",
    "human_mode": "Our team member will reply here shortly.",
    "degraded": "I'm in a limited mode right now, so I can only answer simple questions.",
    "image_unreadable": "Sorry, I couldn't look at that photo just now. Could you tell me what "
    "you're looking for instead?",
}


def _opt_line(o: dict) -> str:
    line = f"{o['property']} – {o['room']}: {o['total']} total for {o['nights']} night"
    line += "s" if o["nights"] != 1 else ""
    if o.get("units", 1) > 1:
        line += f" ({o['units']} rooms)"
    return line


def _without(facts: Facts, kind: str) -> Facts:
    out = Facts()
    out.items = [f for f in facts.items if f.get("type") != kind]
    return out


def render(hint: str | None, facts: Facts, language: str = "en") -> str:
    lang = language if language in SLOT_Q else "en"
    trip = facts.first("trip") or {}
    dates_note = ""
    if trip.get("dates") and not trip.get("dates_confirmed"):
        dates_note = f" (for {trip['dates']}, right?)"

    if hint in FIXED:
        return FIXED[hint]
    if hint == "ask_slot":
        ask = facts.first("ask")
        q = SLOT_Q[lang][ask["slot"]].format(options=", ".join(ask["options"]))
        return ("Hi! " + q) if ask.get("greet") else q
    if hint in ("recommend", "sold_out_alternative"):
        parts = []
        so = facts.first("sold_out")
        if so:
            parts.append(f"The {so['room']} is sold out for {so['dates']}.")
        relax = facts.first("relaxation")
        if relax:
            parts.append(f"To find options I {relax['changed']}.")
        opts = facts.of_type("option")
        parts.append("Here's what I found" + dates_note + ":")
        parts += [f"{o['rank']}. {_opt_line(o)}" for o in opts]
        parts.append("Shall I hold the first one for 24 hours?")
        return "\n".join(parts)
    if hint == "quote":
        q = facts.first("quote")
        if facts.first("no_discount"):
            return FIXED["no_discount"] + " " + render("quote", _without(facts, "no_discount"))
        return (
            f"{q['property']} – {q['room']} for {q['dates']}: rooms {q['rooms_total']}, "
            f"{q['tax_label']} {q['tax']}, total {q['total']}. "
            "Shall I hold it for 24 hours?"
        )
    if hint == "hold":
        h = facts.first("hold")
        return (
            f"Done! It's held for you until {h['expires']}. Total {h['total']}. "
            "You can pay (demo) from the checkout page."
        )
    if hint == "hold_exists":
        h = facts.first("hold")
        return f"You already have a hold until {h['expires']}. You can pay from the checkout page."
    if hint == "pay_link":
        h = facts.first("hold")
        if h:
            return f"Your hold is ready to pay (demo) on the checkout page, until {h['expires']}."
        return "Let's first pick a room and hold it. Then you can pay."
    if hint == "hold_failed":
        return "Sorry, that room just got taken. Shall I show you other options?"
    if hint == "policy":
        lines = []
        for p in facts.of_type("policy"):
            if p["known"]:
                lines.append(f"{p['property']}: {p['text']}")
            else:
                lines.append(f"{p['property']}: I don't have that detail. I can check with them.")
        return "\n".join(lines) or "I don't have that detail. Shall I check with the property?"
    if hint == "detail":
        d = facts.first("room_detail")
        if d and d["known"]:
            return f"Yes, the {d['room']} at {d['property']} has {d['field']}."
        if d:
            return (
                f"I don't have that detail for the {d['room']} at {d['property']}. "
                "Shall I check with the property?"
            )
        return "I don't have that detail. Shall I check with the property?"
    if hint == "capacity":
        c = facts.first("capacity_issue")
        lines = [
            f"The {c['room']} at {c['property']} sleeps {c['sleeps']}, and you're {c['guests']}."
        ]
        for a in facts.of_type("alternative"):
            label = "A bigger room" if a["kind"] == "bigger_room" else "Two rooms"
            lines.append(f"{label}: {_opt_line(a)}.")
        lines.append("Which would you prefer?")
        return " ".join(lines)
    if hint == "no_cheaper":
        n = facts.first("no_cheaper")
        per_night = n["current_per_night"]
        return f"This is already the best price that fits your trip ({per_night} a night)."
    if hint == "no_match":
        nm = facts.first("no_match") or {}
        ms = facts.of_type("min_stay")
        if ms:
            m = ms[0]
            return (
                f"{m['property']} needs a minimum of {m['min_nights']} nights for that "
                "check-in day. Would you like to add a night?"
            )
        el = facts.first("elsewhere")
        msg = f"I couldn't find a match in {nm.get('destination') or 'that area'} for those dates."
        if el:
            msg += f" {', '.join(el['regions_with_match'])} has options that fit. Want to see them?"
        return msg
    if hint == "issue":
        codes = [f["code"] for f in facts.of_type("issue")]
        return ISSUE_TEXT.get(codes[0], FIXED["clarify"]) if codes else FIXED["clarify"]
    if hint == "ask_which_option":
        w = facts.first("which_option")
        return "Which one do you mean: " + " or ".join(w["options"]) + "?"
    if hint == "ask_which_property":
        return "Which property would you like to know about?"
    if hint in ("image_exact", "image_exact_priced"):
        m = facts.first("image_match")
        if hint == "image_exact_priced":
            opts = facts.of_type("option")
            lines = [f"That's {m['property']} in {m['area']}!"] + [
                f"{o['rank']}. {_opt_line(o)}" for o in opts
            ]
            return "\n".join(lines + ["Shall I hold the first one for 24 hours?"])
        ask = facts.first("ask")
        q = (
            (" " + SLOT_Q[lang][ask["slot"]].format(options=", ".join(ask["options"])))
            if ask
            else ""
        )
        return f"That's {m['property']} in {m['area']}, {m['region']}.{q}"
    if hint == "image_similar":
        m = facts.first("image_match")
        names = ", ".join(c["property"] for c in m["similar"])
        return (
            f"I can't tell exactly which place that is, but these are similar: {names}. "
            "Want to hear more about one?"
        )
    if hint == "image_none":
        return "That doesn't look like a place to stay. What kind of trip are you planning?"
    if hint == "faq":
        return facts.first("faq")["answer"]
    return FIXED["clarify"]
