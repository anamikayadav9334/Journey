"""Understand step (7.2 #2): LLM -> UnderstandResult JSON. One repair retry, else None."""

import json
from dataclasses import dataclass

from pydantic import ValidationError

from app.core.state import WHITELIST
from app.llm.client import LLMClient, LLMRequest
from app.llm.prompt_loader import load
from app.models.enums import POLICY_TOPICS
from app.schemas.trip import TripState
from app.schemas.understand import GEMINI_SCHEMA, INTENTS, UnderstandResult
from app.services.catalog import Catalog


@dataclass
class UnderstandOutcome:
    result: UnderstandResult | None
    prompt_version: str
    repaired: bool = False
    error: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None


def system_prompt(catalog: Catalog, amenity_vocab: list[str]) -> tuple[str, str]:
    regions = sorted({p.region for p in catalog.properties.values()})
    areas = sorted({p.area for p in catalog.properties.values()})
    return load(
        "understand",
        intents=", ".join(INTENTS),
        paths=", ".join(sorted(WHITELIST)),
        regions=", ".join(regions),
        areas=", ".join(areas),
        amenities=", ".join(amenity_vocab),
        policy_topics=", ".join(POLICY_TOPICS),
    )


def user_payload(state: TripState, history: list[dict], message: str, image_tags=None) -> str:
    compact = state.model_dump(
        mode="json",
        exclude={"missing", "version", "quote", "hold"},
        exclude_defaults=True,
    )
    payload = {
        "trip_state": compact,
        "last_presented_options": [o.label for o in state.last_presented_options],
        "recent_messages": history[-6:],
        "image_tags": image_tags or [],
        "guest_message": message,
    }
    return json.dumps(payload, ensure_ascii=False)


def _parse(text: str) -> UnderstandResult:
    return UnderstandResult.model_validate(json.loads(text))


async def understand(
    llm: LLMClient,
    *,
    catalog: Catalog,
    amenity_vocab: list[str],
    state: TripState,
    history: list[dict],
    message: str,
    session_id=None,
    turn_id=None,
    on_queued=None,
    deadline: float | None = None,
    image_tags: list[str] | None = None,
) -> UnderstandOutcome:
    """Raises LLMUnavailable if no model answers (caller falls back to templates)."""
    system, version = system_prompt(catalog, amenity_vocab)
    contents = [user_payload(state, history, message, image_tags)]
    req = LLMRequest("understand", system, contents, GEMINI_SCHEMA, 0.0, 1024, version)
    resp = await llm.call(
        req, session_id=session_id, turn_id=turn_id, on_queued=on_queued, deadline=deadline
    )
    out = UnderstandOutcome(None, version, model=resp.model, tokens_in=resp.tokens_in,
                            tokens_out=resp.tokens_out)  # fmt: skip
    try:
        out.result = _parse(resp.text)
        return out
    except (json.JSONDecodeError, ValidationError) as e:
        out.error = str(e)[:300]
    # One repair attempt with the validation error listed.
    repair = LLMRequest(
        "understand",
        system,
        [*contents, resp.text, f"That JSON was invalid: {out.error}. Return corrected JSON only."],
        GEMINI_SCHEMA,
        0.0,
        1024,
        version,
    )
    resp2 = await llm.call(
        repair, session_id=session_id, turn_id=turn_id, on_queued=on_queued, deadline=deadline
    )
    out.tokens_in += resp2.tokens_in
    out.tokens_out += resp2.tokens_out
    out.repaired = True
    try:
        out.result = _parse(resp2.text)
        out.error = None
    except (json.JSONDecodeError, ValidationError) as e:
        out.error = str(e)[:300]
    return out
