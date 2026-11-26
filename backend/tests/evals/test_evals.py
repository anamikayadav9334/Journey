"""Replays the recorded eval conversations (section 24). Opt-in: `pytest -m eval`
(it wipes and re-seeds TEST_DATABASE_URL with the frozen date, so it runs on its own)."""

import pytest

from tests.evals.harness import render_report
from tests.evals.run import REPORT, run_all

pytestmark = pytest.mark.eval


async def test_eval_conversations_replay():
    results = await run_all(record=False)
    REPORT.write_text(render_report(results, "replay"))
    failed = [f"{r.conv.id}: {r.error or 'checks failed'}" for r in results if not r.passed]
    assert not failed, "see tests/evals/REPORT.md\n" + "\n".join(failed)
