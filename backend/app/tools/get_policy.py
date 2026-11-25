"""Tool 5: the only source of policy answers."""

from app.models.enums import POLICY_TOPICS
from app.schemas.tools import GetPolicyIn
from app.tools.base import ToolContext, ToolFailure


async def get_policy(ctx: ToolContext, inp: GetPolicyIn) -> dict:
    cat = await ctx.catalog.get()
    prop = cat.properties.get(inp.property_id)
    if not prop:
        raise ToolFailure("NOT_FOUND", f"property_id {inp.property_id} not found")
    topic = inp.topic.strip().lower()
    if topic not in POLICY_TOPICS:
        return {"property_id": prop.id, "topic": topic, "known": False, "reason": "unknown_topic"}
    text = prop.policies.get(topic)
    if text is None:
        return {"property_id": prop.id, "topic": topic, "known": False}
    return {"property_id": prop.id, "property_name": prop.name, "topic": topic, "known": True,
            "text": text}  # fmt: skip
