"""Vision step for the image route (7.1: vision + understand + respond).
The LLM only *describes* the photo (verbatim sign text + tags); matching is done in code
by tool 7 (D8: "exact" only via a name match)."""

import json

from pydantic import BaseModel, Field, ValidationError

from app.llm.client import LLMClient, LLMRequest
from app.llm.prompt_loader import load

VISION_TAGS = [
    "villa", "pool", "private_pool", "beach", "sea_view", "mountain", "snow", "heritage",
    "palace", "houseboat", "backwaters", "garden", "modern", "rustic", "interior", "bedroom",
    "bathroom",
]  # fmt: skip

VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "ocr_text": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string", "enum": VISION_TAGS}},
        "is_property_photo": {"type": "boolean"},
    },
    "required": ["ocr_text", "tags", "is_property_photo"],
}


class VisionResult(BaseModel):
    ocr_text: str = ""
    tags: list[str] = Field(default_factory=list)
    is_property_photo: bool = False

    def clean(self) -> "VisionResult":
        self.ocr_text = self.ocr_text.strip()[:300]
        self.tags = [t for t in dict.fromkeys(self.tags) if t in VISION_TAGS]
        return self


async def describe_image(
    llm: LLMClient, image: bytes, mime: str, *, session_id=None, turn_id=None, deadline=None
) -> tuple[VisionResult | None, str]:
    """-> (result or None if unreadable, prompt_version). Raises LLMUnavailable."""
    system, version = load("vision", vocabulary=", ".join(VISION_TAGS))
    req = LLMRequest(
        "vision",
        system,
        [{"image_bytes": image, "mime": mime}, "Describe this photo."],
        VISION_SCHEMA,
        0.0,
        512,
        version,
    )
    resp = await llm.call(req, session_id=session_id, turn_id=turn_id, deadline=deadline)
    try:
        return VisionResult.model_validate(json.loads(resp.text)).clean(), version
    except (json.JSONDecodeError, ValidationError):
        return None, version
