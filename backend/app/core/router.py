"""Route selection, cheapest path first (section 7.1)."""

from enum import StrEnum

from app.core.faq import FaqEntry, FaqIndex, looks_like_trip_change

QUESTION = ("?", "how", "what", "can i", "is this", "do you", "kya", "kaise")


class Route(StrEnum):
    HUMAN = "human"
    ACTION = "action"
    FAQ = "faq"
    NORMAL = "normal"
    IMAGE = "image"
    DEGRADED = "degraded"


def choose_route(
    *,
    session_mode: str,
    message: str | None,
    action: dict | None,
    image_id: str | None,
    degraded: bool,
    faq: FaqIndex | None,
) -> tuple[Route, FaqEntry | None]:
    if session_mode == "human":
        return Route.HUMAN, None
    if action:
        return Route.ACTION, None
    text = (message or "").strip()
    hit = None
    if faq and text and not looks_like_trip_change(text):
        low = text.lower()
        if any(q in low for q in QUESTION):
            m = faq.match(text)
            # Asking for a person must reach the planner (handoff), never a canned FAQ.
            hit = m[0] if m and m[0].slug != "talk-to-human" else None
    if hit:
        return Route.FAQ, hit
    if degraded:
        return Route.DEGRADED, None
    if image_id:
        return Route.IMAGE, None
    return Route.NORMAL, None
