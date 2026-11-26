"""Run the eval conversations and write tests/evals/REPORT.md.

    python -m tests.evals.run                 # replay recorded LLM answers (no quota)
    python -m tests.evals.run --record        # call real Gemini, (re)write fixtures
    python -m tests.evals.run --only 05 13a   # a subset

Uses TEST_DATABASE_URL (wiped, re-migrated and seeded with the frozen date).
"""

import argparse
import asyncio
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import BACKEND_DIR, get_settings, normalize_db_url
from app.db import make_engine
from app.llm.client import GeminiBackend
from app.services.runtime import build_services
from seed.seed import run_seed
from tests.evals.conversations import CONVERSATIONS
from tests.evals.harness import (
    FROZEN_TODAY,
    AlwaysRateLimited,
    ConvOutcome,
    Recorder,
    Replayer,
    Runner,
    frozen_clock,
    load_fixture,
    make_client,
    render_report,
    save_fixture,
)

REPORT = Path(__file__).parent / "REPORT.md"
RECORD_PACE_S = 5.0  # ~12 calls/min, under the free-tier RPM
RECORD_TRIES = 3
RECORD_RETRY_WAIT_S = 65


def _db_url() -> str:
    url = normalize_db_url(get_settings().test_database_url)
    if not url or "test" not in url.rsplit("/", 1)[-1].split("?")[0]:
        sys.exit("TEST_DATABASE_URL must be set and name a database containing 'test'")
    return url


async def prepare_db(url: str):
    engine = make_engine(url, null_pool=True)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["url"] = url
    cfg.attributes["configure_logger"] = False
    await asyncio.to_thread(command.upgrade, cfg, "head")
    engine = make_engine(url, pool_size=5)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    await run_seed(sm, today=FROZEN_TODAY)
    return engine, sm


async def run_all(record: bool = False, only: list[str] | None = None) -> list[ConvOutcome]:
    base = get_settings()
    settings = base.model_copy(
        update={"turn_timeout_s": 120, "image_turn_timeout_s": 120, "tool_timeout_s": 60}
    )
    if record and not settings.gemini_api_key:
        sys.exit("--record needs GEMINI_API_KEY in backend/.env")
    engine, sm = await prepare_db(_db_url())
    services = await build_services(settings, sm, use_llm=False)
    services.clock = frozen_clock
    results = []
    try:
        for conv in CONVERSATIONS:
            if only and conv.id not in only:
                continue
            out = None
            for attempt in range(1, RECORD_TRIES + 1):
                recorder = None
                if conv.llm == "failing":
                    backend = AlwaysRateLimited()
                elif record:
                    recorder = backend = Recorder(
                        GeminiBackend(settings.gemini_api_key, settings.llm_thinking_budget),
                        min_interval_s=RECORD_PACE_S,
                    )
                else:
                    calls = load_fixture(conv.id)
                    if calls is None:
                        out = ConvOutcome(conv, [], error="no fixture: run --record")
                        break
                    backend = Replayer(calls)
                services.llm = make_client(
                    backend, settings, sleep=asyncio.sleep if record else None
                )
                out = await Runner(services, backend).run(conv)
                if recorder is None:
                    break
                if recorder.had_provider_errors and attempt < RECORD_TRIES:
                    # quota / network noise is not what we evaluate: wait, record again
                    print(f"{conv.id:>4} provider errors while recording; retry {attempt}")
                    await asyncio.sleep(RECORD_RETRY_WAIT_S)
                    continue
                save_fixture(conv.id, recorder.calls)
                break
            results.append(out)
            print(f"{conv.id:>4} {'PASS' if out.passed else 'FAIL'}  {conv.title}", flush=True)
    finally:
        await engine.dispose()
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    results = asyncio.run(run_all(a.record, a.only))
    REPORT.write_text(render_report(results, "record (live Gemini)" if a.record else "replay"))
    print(f"\nreport: {REPORT}")
    sys.exit(0 if all(r.passed for r in results) else 1)


if __name__ == "__main__":
    main()
