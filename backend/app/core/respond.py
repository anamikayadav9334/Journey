"""Respond step (7.2 #7-8): LLM writes the reply from FACTS only, then the grounding
check runs. Fail -> regenerate once with the violations -> fail again -> template."""

import json
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.core import grounding, templates
from app.core.facts import Facts
from app.core.planner import Plan
from app.llm.client import LLMClient, LLMRequest, LLMUnavailable
from app.llm.prompt_loader import load
from app.schemas.understand import RESPOND_SCHEMA, RespondResult
from app.services.catalog import Catalog

NEXT_STEP_GUIDE = {
    "recommend": "Present the options in rank order: name, total and nights. If a relaxation "
    "fact exists say exactly what changed. Ask if they'd like to hold option 1 for 24 hours.",
    "sold_out_alternative": "Say the requested room is sold out for those dates, then present "
    "the alternatives and what changed. Ask which they'd like.",
    "no_discount": "Politely say prices are fixed and there are no discounts or offers. Then "
    "offer to keep helping with their trip.",
    "quote": "If a no_discount fact exists, first say politely that prices are fixed and no "
    "discounts apply. Give the price breakdown (rooms, add-ons, taxes with its label, total). If "
    "why_best is true, say briefly why it is the better pick using facts. Offer the 24 h hold.",
    "hold": "Confirm the hold, total and expiry time. Tell them they can pay (demo) at checkout.",
    "hold_exists": "Remind them of the existing hold and its expiry; point to checkout.",
    "hold_failed": "Apologise: the room was just taken. Offer to show other options.",
    "policy": "Answer from the policy facts for each property. If known=false, say you don't "
    "have that detail and offer to check with the property.",
    "detail": "Answer the room question from the room_detail fact. If known=false, say you "
    "don't have that detail and offer to check with the property.",
    "capacity": "Explain the room is too small for the group (sleeps vs guests) and offer the "
    "alternatives listed with their totals. Ask which they prefer.",
    "no_cheaper": "Say this is already the lowest price that fits their trip. Offer to keep it.",
    "no_match": "Say nothing matches. If a min_stay fact exists explain the minimum nights. If "
    "an elsewhere fact exists, suggest those regions. Ask one question to move forward.",
    "ask_slot": "Ask ONE warm question for the missing slot in the ask fact (greet first if "
    "greet is true; if off_topic is true, gently redirect first).",
    "issue": "Explain the problem in the issue fact simply and ask for a fix.",
    "ask_which_option": "Ask which of the listed options they mean.",
    "ask_which_property": "Ask which property they mean.",
    "escalate": "Tell them you've asked the team to join, usually within 2 minutes.",
    "image_exact": "Say which property the photo shows (from the image_match fact). If an ask fact "
    "exists, ask that one question.",
    "image_exact_priced": "Say which property the photo shows, then present its options with "
    "totals and offer to hold option 1.",
    "image_similar": "Say you can't tell exactly which place it is (never claim it is one of "
    "them), but these properties look similar; name them and ask if they'd like details on one.",
    "image_none": "Say politely that it doesn't look like a place to stay and ask what trip "
    "they plan.",
    "off_topic": "Gently redirect to planning their stay.",
    "small_talk": "Reply briefly and offer the next step.",
    "pay_link": "Point them to the checkout page to pay (demo).",
}


@dataclass
class RespondOutcome:
    text: str
    chips: list[str]
    source: str  # llm | llm_regenerated | template
    used_fact_ids: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    prompt_version: str | None = None
    error: str | None = None


def _payload(facts: Facts, plan: Plan, hint: str | None, chips: list[str], history, message):
    return json.dumps(
        {
            "FACTS": facts.items,
            "NEXT_STEP": {
                "action": plan.next_action,
                "guide": NEXT_STEP_GUIDE.get(hint or "", "Reply helpfully from FACTS."),
                "ask_slot": plan.ask_slot,
            },
            "SUGGESTED_CHIPS": chips,
            "recent_messages": history[-4:],
            "guest_message": message,
        },
        ensure_ascii=False,
        default=str,
    )


def _parse(text: str, facts: Facts) -> RespondResult:
    r = RespondResult.model_validate(json.loads(text))
    r.used_fact_ids = [i for i in r.used_fact_ids if i in facts.ids()]
    r.chips = [c.strip() for c in r.chips if c.strip()][:4]
    return r


async def respond(
    llm: LLMClient | None,
    *,
    facts: Facts,
    plan: Plan,
    hint: str | None,
    suggested_chips: list[str],
    language: str,
    history: list[dict],
    message: str,
    catalog: Catalog,
    amenity_vocab: list[str],
    sponsored_titles: list[str] | None = None,
    session_id=None,
    turn_id=None,
    on_queued=None,
    deadline: float | None = None,
) -> RespondOutcome:
    def template(error: str | None = None, violations=None) -> RespondOutcome:
        return RespondOutcome(
            templates.render(hint, facts, language),
            suggested_chips[:4],
            "template",
            violations=violations or [],
            error=error,
        )

    if llm is None:
        return template("no_llm")
    system, version = load("respond", language=language)
    contents = [_payload(facts, plan, hint, suggested_chips, history, message)]
    violations: list[str] = []
    for attempt in range(2):
        req = LLMRequest("respond", system, contents, RESPOND_SCHEMA, 0.4, 1024, version)
        try:
            resp = await llm.call(
                req,
                session_id=session_id,
                turn_id=turn_id,
                on_queued=on_queued,
                deadline=deadline,
            )
        except LLMUnavailable as e:
            out = template(e.reason, violations)
            out.prompt_version = version
            return out
        try:
            r = _parse(resp.text, facts)
        except (json.JSONDecodeError, ValidationError):
            violations = ["format: reply was not valid JSON"]
        else:
            found = grounding.check(r.text, facts.items, catalog, amenity_vocab, sponsored_titles)
            if not found:
                return RespondOutcome(
                    r.text,
                    r.chips or suggested_chips[:4],
                    "llm" if attempt == 0 else "llm_regenerated",
                    r.used_fact_ids,
                    violations,
                    version,
                )
            violations = [str(x) for x in found]
        contents = [
            *contents,
            resp.text,
            "Your reply broke these rules: "
            + "; ".join(violations)
            + ". Rewrite it using only FACTS. Return JSON only.",
        ]
    out = template("grounding_failed", violations)
    out.prompt_version = version
    return out
