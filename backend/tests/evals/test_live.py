"""Opt-in smoke test against real Gemini + the configured DB: `pytest -m live`.

Never runs in CI (uses free-tier quota). Asserts only what code guarantees: the turn
completes, numbers shown are grounded (or a template was used), state moves forward.
"""

import os

import pytest

from app.config import get_settings
from app.core.pipeline import Pipeline
from app.services.runtime import build_services

pytestmark = pytest.mark.live


@pytest.mark.skipif(
    not os.environ.get("GEMINI_API_KEY") and not get_settings().gemini_api_key,
    reason="no Gemini key",
)
async def test_live_happy_path(env):
    services = await build_services(get_settings(), env.sm)
    assert services.llm is not None, "set LLM_MODEL_* in backend/.env"
    pipe = Pipeline(services)
    r1 = await pipe.handle(env.session_id, text="Hi! Villa in North Goa next weekend please")
    assert r1.text and r1.trace["route"] == "normal"
    r2 = await pipe.handle(env.session_id, text="We are 3 friends, private pool, under 20k a night")
    assert r2.text
    assert r2.state["destination"]["region"] == "North Goa"
    assert r2.state["guests"]["adults"] == 3
    assert r2.trace["plan"]["next_action"] == "recommend"
    assert r2.trace["respond"]["violations"] == [] or r2.trace["reply_source"] == "template"
