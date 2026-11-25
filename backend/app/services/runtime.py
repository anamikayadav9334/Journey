"""Wires the long-lived services once per process (CLI now, API in Phase 5)."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import BACKEND_DIR, Settings
from app.core.faq import FaqEntry, FaqIndex
from app.llm.breaker import CircuitBreaker
from app.llm.budget import DailyBudget
from app.llm.client import GeminiBackend, LLMClient
from app.llm.limiter import Limiter
from app.models import Faq
from app.services.audit import record_event
from app.services.availability_cache import AvailabilityCache
from app.services.catalog import CatalogService

AMENITIES_FILE = BACKEND_DIR / "seed" / "data" / "amenities.json"


def load_amenity_vocab() -> list[str]:
    return json.loads(AMENITIES_FILE.read_text())["amenities"]


@dataclass
class Services:
    sm: async_sessionmaker[AsyncSession]
    settings: Settings
    catalog: CatalogService
    availability: AvailabilityCache
    llm: LLMClient | None
    faq: FaqIndex
    amenity_vocab: list[str]
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


async def load_faq_index(sm: async_sessionmaker[AsyncSession]) -> FaqIndex:
    async with sm() as s:
        rows = (await s.scalars(select(Faq).where(Faq.scope == "site").order_by(Faq.id))).all()
    return FaqIndex([FaqEntry(f.slug, f.question, f.answer, tuple(f.keywords)) for f in rows])


def build_llm(settings: Settings, sm) -> LLMClient | None:
    if not (
        settings.gemini_api_key and settings.llm_model_understand and settings.llm_model_respond
    ):
        return None
    models = {
        "understand": settings.llm_model_understand,
        "respond": settings.llm_model_respond,
        "vision": settings.llm_model_vision or settings.llm_model_respond,
    }
    rpm = {
        settings.llm_model_understand: settings.llm_rpm_understand,
        settings.llm_model_respond: settings.llm_rpm_respond,
    }
    if settings.llm_model_vision:
        rpm.setdefault(settings.llm_model_vision, settings.llm_rpm_vision)

    async def sink(**kw):
        await record_event(sm, **kw)

    return LLMClient(
        GeminiBackend(settings.gemini_api_key, settings.llm_thinking_budget),
        models=models,
        fallback_model=settings.llm_model_fallback or None,
        limiter=Limiter(rpm, default_rpm=10, max_wait_s=settings.queue_max_wait_s),
        budget=DailyBudget(sm, settings.daily_token_budget),
        breaker=CircuitBreaker(),
        call_timeout_s=settings.llm_call_timeout_s,
        event_sink=sink,
    )


async def build_services(
    settings: Settings, sm: async_sessionmaker[AsyncSession], *, llm=None, use_llm: bool = True
) -> Services:
    catalog = CatalogService(sm)
    await catalog.get()
    return Services(
        sm=sm,
        settings=settings,
        catalog=catalog,
        availability=AvailabilityCache(),
        llm=llm if llm is not None else (build_llm(settings, sm) if use_llm else None),
        faq=await load_faq_index(sm),
        amenity_vocab=load_amenity_vocab(),
    )
