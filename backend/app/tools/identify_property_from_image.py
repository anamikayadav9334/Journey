"""Tool 7 (section 14): which property is in the guest's photo?

- "exact": the photo's sign text fuzzy-matches a property name (WRatio >= 85). Only this way.
- "similar": tag overlap (Jaccard) with property tags -> top 3, always labelled similar.
- "none": not a property photo, or nothing in common.
Reads the vision description stored on the image row by the pipeline (no LLM here: fast)."""

from rapidfuzz import fuzz, process, utils

from app.models import Image as ImageRow
from app.schemas.tools import IdentifyImageIn
from app.services.catalog import Catalog, PropertyC
from app.tools.base import ToolContext, ToolFailure

EXACT_MIN = 85
GENERIC = {"interior", "bedroom", "bathroom", "modern"}  # say little about *which* property
AMENITY_TAGS = {
    "private_pool": {"pool", "private_pool"},
    "shared_pool": {"pool"},
    "sea_view": {"sea_view", "beach"},
    "beach_access": {"beach"},
    "mountain_view": {"mountain"},
    "lake_view": {"heritage"},
    "garden": {"garden"},
}


def property_tags(cat: Catalog, p: PropertyC) -> set[str]:
    tags = set(p.tags)
    for rid in p.room_ids:
        for a in cat.room_amenities(cat.rooms[rid]):
            tags |= AMENITY_TAGS.get(a, set())
    return tags


def match_image(cat: Catalog, ocr_text: str, tags: list[str], is_property: bool) -> dict:
    names = {p.id: p.name for p in cat.properties.values()}
    if ocr_text and len(ocr_text.strip()) >= 3:
        hit = process.extractOne(
            ocr_text, names, scorer=fuzz.WRatio, processor=utils.default_process
        )
        if hit and hit[1] >= EXACT_MIN:
            p = cat.properties[hit[2]]
            return {
                "match": "exact",
                "property_id": p.id,
                "property_name": p.name,
                "score": round(hit[1], 1),
                "candidates": [],
            }
    if not is_property:
        return {"match": "none", "reason": "not_property", "candidates": []}
    img = set(tags) - GENERIC
    scored = []
    for p in cat.properties.values():
        pt = property_tags(cat, p)
        union = img | pt
        score = len(img & pt) / len(union) if union else 0.0
        if score > 0:
            scored.append((score, p))
    scored.sort(key=lambda x: (-x[0], x[1].id))
    if not scored:
        return {"match": "none", "reason": "no_similar", "candidates": []}
    return {
        "match": "similar",
        "candidates": [
            {
                "property_id": p.id,
                "property_name": p.name,
                "region": p.region,
                "score": round(s, 3),
                "shared_tags": sorted(img & property_tags(cat, p)),
            }
            for s, p in scored[:3]
        ],
    }


async def identify_property_from_image(ctx: ToolContext, inp: IdentifyImageIn) -> dict:
    async with ctx.sessionmaker() as s:
        row = await s.get(ImageRow, inp.image_id)
    if row is None or row.session_id != inp.session_id:
        raise ToolFailure("NOT_FOUND", "image not found for this session")
    described = row.tags or {}
    if "tags" not in described:
        raise ToolFailure("VALIDATION", "image has not been described yet")
    cat = await ctx.catalog.get()
    out = match_image(
        cat,
        row.ocr_text or "",
        described.get("tags", []),
        described.get("is_property_photo", False),
    )
    return {**out, "tags": described.get("tags", []), "ocr_text": row.ocr_text or ""}
