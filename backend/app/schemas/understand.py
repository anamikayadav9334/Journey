"""UnderstandResult (section 7.3) + the JSON schema Gemini must follow.

`deltas[].value` is always a string on the wire (Gemini schemas need one type);
state.py coerces it ("4" -> 4, "true" -> True). One list item per delta.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.trip import DateExpression, Delta

INTENTS = [
    "search", "refine", "ask_detail", "ask_policy", "compare", "select", "confirm_hold", "pay",
    "cheaper", "other_option", "greeting", "thanks", "human", "complaint", "off_topic", "faq",
]  # fmt: skip
REFERENCE_TYPES = ["none", "ordinal", "anaphora", "named"]
DATE_KINDS = ["range", "check_in", "check_out", "extend", "shorten"]


class Reference(BaseModel):
    type: Literal["none", "ordinal", "anaphora", "named"] = "none"
    value: str | None = None


class DetailQuestion(BaseModel):
    topic: str
    property_ref: str | None = "current"


class UnderstandResult(BaseModel):
    intent: str = "other"
    deltas: list[Delta] = Field(default_factory=list)
    date_expressions: list[DateExpression] = Field(default_factory=list)
    reference: Reference = Field(default_factory=Reference)
    detail_question: DetailQuestion | None = None
    language: Literal["en", "hinglish"] = "en"
    sentiment: Literal["positive", "neutral", "frustrated"] = "neutral"
    wants_human: bool = False


GEMINI_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "deltas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["set", "add", "remove", "clear"]},
                    "path": {"type": "string"},
                    "value": {"type": "string", "nullable": True},
                },
                "required": ["op", "path"],
            },
        },
        "date_expressions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": DATE_KINDS},
                    "text": {"type": "string"},
                    "nights_delta": {"type": "integer", "nullable": True},
                },
                "required": ["kind", "text"],
            },
        },
        "reference": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": REFERENCE_TYPES},
                "value": {"type": "string", "nullable": True},
            },
            "required": ["type"],
        },
        "detail_question": {
            "type": "object",
            "nullable": True,
            "properties": {
                "topic": {"type": "string"},
                "property_ref": {"type": "string", "nullable": True},
            },
            "required": ["topic"],
        },
        "language": {"type": "string", "enum": ["en", "hinglish"]},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "frustrated"]},
        "wants_human": {"type": "boolean"},
    },
    "required": ["intent", "deltas", "date_expressions", "reference", "language", "sentiment",
                 "wants_human"],
}  # fmt: skip


class RespondResult(BaseModel):
    text: str
    chips: list[str] = Field(default_factory=list, max_length=4)
    used_fact_ids: list[str] = Field(default_factory=list)


RESPOND_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "chips": {"type": "array", "items": {"type": "string"}},
        "used_fact_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["text", "chips", "used_fact_ids"],
}
