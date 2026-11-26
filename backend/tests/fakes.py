"""Shared fakes: a scripted LLM backend (no Gemini quota) + UnderstandResult builder."""

import json

from app.llm.client import BackendError


def U(intent="search", deltas=(), dates=(), ref=None, dq=None, **kw) -> dict:
    return {
        "intent": intent,
        "deltas": [{"op": o, "path": p, "value": v} for o, p, v in deltas],
        "date_expressions": [{"kind": k, "text": t} for k, t in dates],
        "reference": {"type": ref[0], "value": ref[1]} if ref else {"type": "none"},
        "detail_question": {"topic": dq[0], "property_ref": dq[1]} if dq else None,
        "language": kw.pop("language", "en"),
        "sentiment": kw.pop("sentiment", "neutral"),
        "wants_human": kw.pop("wants_human", False),
    }


class ScriptedLLM:
    """understand -> next scripted dict; respond -> scripted text or a harmless default."""

    def __init__(self):
        self.understand: list = []
        self.respond: list[str] = []
        self.calls: list[str] = []
        self.fail_all = False
        self.vision: list[dict] = []

    async def generate(self, model, req):
        self.calls.append(req.step)
        if self.fail_all:
            raise BackendError("rate_limited")
        if req.step == "vision":
            return json.dumps(self.vision.pop(0)), 300, 40
        if req.step == "understand":
            return json.dumps(self.understand.pop(0)), 100, 30
        text = self.respond.pop(0) if self.respond else "Here you go."
        return json.dumps({"text": text, "chips": [], "used_fact_ids": []}), 200, 40
