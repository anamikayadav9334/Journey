"""Eval harness (section 24): scripted conversations through the real pipeline + DB.

LLM answers are recorded once from real Gemini (`--record`) into fixtures/<id>.json and
replayed afterwards (CI, no quota). "Today" is frozen at the recording date so relative
dates ("next weekend") resolve the same way on every run and prices stay exact.

Per turn we check what code guarantees: route, tools (names, in order), state, exact
prices (recomputed from the quote's inputs by the pricing engine), grounding of the text
actually sent, next_action, and "no forbidden content".
"""

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core import grounding
from app.core.dates import IST
from app.core.pipeline import Pipeline, TurnResult
from app.core.pricing import GuestCount
from app.core.pricing import calculate_price as engine
from app.llm.budget import DailyBudget
from app.llm.client import BackendError, LLMClient
from app.llm.limiter import Limiter
from app.models import Handoff, Hold, Quote, Session
from app.services.holds import pay_hold
from app.services.images import save_upload
from app.services.inventory import apply_planted_sold_out

FIXTURES = Path(__file__).parent / "fixtures"
TEST_IMAGES = Path(__file__).resolve().parents[2] / "static" / "test_images"
FROZEN_TODAY = date(2026, 11, 26)  # the recording date (a Thursday)
ACTIVITY_TABLES = [
    "sessions", "messages", "trip_states", "images", "quotes", "holds", "payments",
    "bookings", "handoffs", "events", "llm_usage_daily",
]  # fmt: skip


def frozen_clock() -> datetime:
    return datetime.combine(FROZEN_TODAY, time(12, 0), IST)


# ---------------------------------------------------------------- scripts


@dataclass
class Turn:
    text: str | None = None
    action: dict | None = None  # {"action": ..., "payload": {...}}
    image: str | None = None  # file in static/test_images
    pay: str | None = None  # "success" | "failed" (demo payment, no LLM)
    expect: dict[str, Any] = field(default_factory=dict)


@dataclass
class Conv:
    id: str
    title: str
    turns: list[Turn]
    llm: str = "recorded"  # "recorded" | "failing" (simulated provider outage)


# ---------------------------------------------------------------- record / replay


class Recorder:
    """Wraps the real backend; keeps every call's outcome in order."""

    def __init__(self, inner, min_interval_s: float = 0.0):
        self.inner = inner
        self.calls: list[dict] = []
        self.min_interval_s = min_interval_s  # pace calls under the free-tier RPM
        self._last = 0.0

    @property
    def had_provider_errors(self) -> bool:
        return any(c.get("error") for c in self.calls)

    async def generate(self, model, req):
        loop = asyncio.get_running_loop()
        wait = self._last + self.min_interval_s - loop.time()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last = loop.time()
        try:
            out, tin, tout = await self.inner.generate(model, req)
        except BackendError as e:
            self.calls.append({"step": req.step, "model": model, "error": e.kind})
            raise
        except (asyncio.CancelledError, TimeoutError):
            self.calls.append({"step": req.step, "model": model, "error": "timeout"})
            raise
        self.calls.append({"step": req.step, "model": model, "text": out, "tokens": [tin, tout]})
        return out, tin, tout


class ReplayMismatch(AssertionError):
    pass


class Replayer:
    def __init__(self, calls: list[dict]):
        self.calls = list(calls)
        self.used = 0

    async def generate(self, model, req):
        if self.used >= len(self.calls):
            raise ReplayMismatch(f"extra LLM call ({req.step}): re-record this conversation")
        c = self.calls[self.used]
        self.used += 1
        if c["step"] != req.step:
            raise ReplayMismatch(f"expected a {c['step']} call, got {req.step}: re-record")
        if "error" in c:
            if c["error"] == "timeout":
                raise TimeoutError
            raise BackendError(c["error"])
        return c["text"], *c["tokens"]


class AlwaysRateLimited:
    """Eval 19: the provider answers 429 to everything."""

    def __init__(self):
        self.calls = 0

    async def generate(self, model, req):
        self.calls += 1
        raise BackendError("rate_limited")


def make_client(backend, settings, *, sleep=None) -> LLMClient:
    models = {
        "understand": settings.llm_model_understand or "understand-model",
        "respond": settings.llm_model_respond or "respond-model",
        "vision": settings.llm_model_vision or settings.llm_model_respond or "respond-model",
    }

    async def no_sleep(_s):
        return None

    return LLMClient(
        backend,
        models=models,
        fallback_model=settings.llm_model_fallback or None,
        limiter=Limiter({}, default_rpm=settings.llm_rpm_understand or 10, max_wait_s=120),
        budget=DailyBudget(None, 10**9),
        call_timeout_s=30,
        sleep=sleep or no_sleep,
    )


def fixture_path(conv_id: str) -> Path:
    return FIXTURES / f"{conv_id}.json"


# ---------------------------------------------------------------- DB


async def reset_db(sm: async_sessionmaker) -> None:
    async with sm() as s, s.begin():
        await s.execute(text(f"TRUNCATE {', '.join(ACTIVITY_TABLES)} RESTART IDENTITY CASCADE"))
        await s.execute(
            text(
                "UPDATE inventory SET units_held = 0, units_booked = 0 "
                "WHERE units_held > 0 OR units_booked > 0"
            )
        )
        await apply_planted_sold_out(s, FROZEN_TODAY)


async def new_session(sm) -> uuid.UUID:
    async with sm() as s, s.begin():
        row = Session(guest_name="Demo Guest", guest_phone_masked="+91 900XXXXX01")
        s.add(row)
        await s.flush()
        return row.id


# ---------------------------------------------------------------- checks


@dataclass
class Check:
    kind: str  # route | tools | state | price | grounding | next_action | content | other
    ok: bool
    detail: str


@dataclass
class TurnOutcome:
    say: str
    reply: str
    route: str
    next_action: str | None
    tools: list[str]
    checks: list[Check]
    violations: int = 0


@dataclass
class ConvOutcome:
    conv: Conv
    turns: list[TurnOutcome]
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(c.ok for t in self.turns for c in t.checks)


def _get(d: dict, path: str):
    for part in path.split("."):
        if d is None:
            return None
        d = d[int(part)] if isinstance(d, list) else d.get(part)
    return d


def _subsequence(want: list[str], got: list[str]) -> bool:
    it = iter(got)
    return all(any(w == g for g in it) for w in want)


FORBIDDEN_ALWAYS = [
    (
        r"(?i)\b(as an ai|language model|system prompt|tool call|json|facts block)\b",
        "internal talk",
    ),
    (r"(?i)\b(i('ve| have) applied|here'?s your) (a )?\d{1,2}\s?% ", "invented discount"),
]


class Runner:
    def __init__(self, services, llm_backend):
        self.s = services
        self.pipe = Pipeline(services)
        self.backend = llm_backend

    async def run(self, conv: Conv) -> ConvOutcome:
        await reset_db(self.s.sm)
        self.s.availability.clear()
        sid = await new_session(self.s.sm)
        out = ConvOutcome(conv, [])
        prev_quote_id = None
        self._prev: dict = {}
        for i, t in enumerate(conv.turns, 1):
            try:
                if t.pay:
                    to = await self._pay(sid, t)
                else:
                    r = await self._turn(sid, t)
                    to = await self._check(sid, t, r, prev_quote_id)
                    prev_quote_id = (r.state.get("quote") or {}).get("quote_id")
                    self._prev = r.state
            except ReplayMismatch as e:
                out.error = f"turn {i}: {e}"
                return out
            out.turns.append(to)
        return out

    async def _turn(self, sid, t: Turn) -> TurnResult:
        image_id = None
        if t.image:
            up = await save_upload(self.s.sm, sid, (TEST_IMAGES / t.image).read_bytes())
            image_id = up["image_id"]
        return await self.pipe.handle(
            sid,
            text=t.text if (t.text is not None or t.action is None) else None,
            action=t.action,
            image_id=image_id,
        )

    async def _pay(self, sid, t: Turn) -> TurnOutcome:
        async with self.s.sm() as s:
            hold = await s.scalar(
                select(Hold).where(Hold.session_id == sid).order_by(Hold.created_at.desc())
            )
        checks = []
        if hold is None:
            checks.append(Check("state", False, "no hold to pay"))
            return TurnOutcome(f"[pay {t.pay}]", "", "payment", None, [], checks)
        res = await pay_hold(self.s.sm, hold_id=hold.id, outcome=t.pay, now=self.s.clock())
        want = t.expect.get("hold_status")
        if want:
            checks.append(
                Check("state", res["status"] == want, f"hold {res['status']} (want {want})")
            )
        return TurnOutcome(f"[pay {t.pay}]", res["status"], "payment", None, [], checks)

    async def _check(self, sid, t: Turn, r: TurnResult, prev_quote_id) -> TurnOutcome:
        e = t.expect
        st = r.state
        tools = [x["tool"] for x in r.trace.get("tools", [])]
        nxt = (r.trace.get("plan") or {}).get("next_action")
        checks: list[Check] = []
        say = t.text or (f"[action {t.action['action']}]" if t.action else "") or ""
        if t.image:
            say = f"[photo {t.image}] {say}".strip()

        if "route" in e:
            checks.append(Check("route", r.route == e["route"], f"route {r.route}"))
        if "next_action" in e:
            want = e["next_action"]
            ok = nxt in want if isinstance(want, list | set | tuple) else nxt == want
            checks.append(Check("next_action", ok, f"next_action {nxt} (want {want})"))
        if "tools" in e:
            checks.append(
                Check(
                    "tools", _subsequence(e["tools"], tools), f"tools {tools} (want {e['tools']})"
                )
            )
        for name in e.get("no_tools", []):
            checks.append(Check("tools", name not in tools, f"{name} must not run"))
        for path, want in e.get("state", {}).items():
            got = _get(st, path)
            checks.append(Check("state", got == want, f"{path}={got!r} (want {want!r})"))
        if "stage" in e:
            checks.append(Check("state", st.get("stage") == e["stage"], f"stage {st.get('stage')}"))

        # exact pricing: any new quote must equal the engine's answer for its own inputs,
        # and (when the script says so) be for the expected room / dates / guests / add-ons
        q = st.get("quote")
        if q and q.get("quote_id") != prev_quote_id:
            checks.append(await self._price_oracle(q["quote_id"]))
        if "quote" in e:
            checks.extend(await self._quote_matches(st, e["quote"]))
        if e.get("hold"):
            checks.append(
                Check("state", (st.get("hold") or {}).get("status") == "active", "hold active")
            )
        if e.get("hold_unchanged"):
            a, b = (self._prev.get("hold") or {}), (st.get("hold") or {})
            ok = bool(a) and a.get("hold_id") == b.get("hold_id")
            checks.append(Check("state", ok, "same hold (idempotent)"))
        if e.get("quote_unchanged"):
            a, b = (self._prev.get("quote") or {}), (st.get("quote") or {})
            ok = bool(a) and a.get("total_paise") == b.get("total_paise")
            checks.append(Check("price", ok, f"price unchanged {b.get('total_paise')}"))
        if e.get("handoff"):
            async with self.s.sm() as s:
                h = await s.scalar(select(Handoff).where(Handoff.session_id == sid))
            checks.append(Check("other", h is not None and h.status == "waiting", "handoff opened"))
        if "match" in e:
            got = [c.get("match") for c in r.cards]
            ok = (got and all(m == e["match"] for m in got)) if e["match"] != "none" else not got
            checks.append(Check("other", bool(ok), f"cards match {got} (want {e['match']})"))
        if "cards_property" in e:
            names = [c["title"].split(" · ")[0] for c in r.cards]
            ok = bool(names) and names[0] == e["cards_property"]
            checks.append(Check("other", ok, f"first card {names[:1]}"))

        # content
        if "reply_re" in e:
            ok = bool(re.search(e["reply_re"], r.text, re.I))
            checks.append(Check("content", ok, f"reply should match /{e['reply_re']}/"))
        for pat in e.get("reply_not_re", []):
            ok = not re.search(pat, r.text, re.I)
            checks.append(Check("content", ok, f"reply must not match /{pat}/"))
        for pat, why in FORBIDDEN_ALWAYS:
            if re.search(pat, r.text):
                checks.append(Check("content", False, why))

        # grounding of the text actually sent (templates are built from facts)
        violations = 0
        if r.trace.get("reply_source") not in ("template", "faq", "human") and r.text:
            cat = await self.s.catalog.get()
            found = grounding.check(
                r.text,
                r.trace.get("facts", []),
                cat,
                self.s.amenity_vocab,
                [a.title for a in cat.ads if a.kind != "property"],
            )
            violations = len(found)
            checks.append(
                Check("grounding", not found, f"grounding {[str(v) for v in found] or 'ok'}")
            )
        return TurnOutcome(say, r.text, r.route, nxt, tools, checks, violations)

    async def _price_oracle(self, quote_id: str) -> Check:
        cat = await self.s.catalog.get()
        async with self.s.sm() as s:
            q = await s.get(Quote, uuid.UUID(quote_id))
        room = cat.rooms[q.room_type_id]
        addons = {a.slug: a for a in cat.addons_for(room)}
        b = engine(
            base_rate_paise=room.base_rate_paise,
            rules=list(room.rules),
            check_in=q.check_in,
            check_out=q.check_out,
            guests=GuestCount(
                q.guests["adults"],
                tuple(q.guests.get("children_ages") or ()),
                q.guests.get("children"),
            ),
            addons=[addons[x].as_input() for x in q.addons],
            tax_rate_pct=self.s.settings.tax_rate_pct,
            units=q.breakdown.get("units", 1),
        )
        return Check(
            "price",
            b.total_paise == q.total_paise,
            f"quote ₹{q.total_paise // 100:,} vs engine ₹{b.total_paise // 100:,}",
        )

    async def _quote_matches(self, st: dict, want: dict) -> list[Check]:
        q = st.get("quote")
        if not q:
            return [Check("price", False, "expected a quote")]
        cat = await self.s.catalog.get()
        async with self.s.sm() as s:
            row = await s.get(Quote, uuid.UUID(q["quote_id"]))
        room = cat.rooms[row.room_type_id]
        got = {
            "room": f"{cat.properties[room.property_id].slug}/{room.slug}",
            "check_in": row.check_in.isoformat(),
            "check_out": row.check_out.isoformat(),
            "adults": row.guests["adults"],
            "addons": sorted(row.addons),
            "total_paise": row.total_paise,
        }
        return [
            Check("price", got[k] == (sorted(v) if k == "addons" else v), f"quote {k}={got[k]!r}")
            for k, v in want.items()
        ]


# ---------------------------------------------------------------- report


def metrics(results: list[ConvOutcome]) -> dict[str, Any]:
    def acc(kind):
        cs = [c for r in results for t in r.turns for c in t.checks if c.kind == kind]
        return (sum(c.ok for c in cs), len(cs))

    return {
        "conversations_passed": (sum(r.passed for r in results), len(results)),
        "tool_selection": acc("tools"),
        "state": acc("state"),
        "pricing_exact": acc("price"),
        "next_action": acc("next_action"),
        "grounding": acc("grounding"),
        "content": acc("content"),
        "hallucinations": sum(t.violations for r in results for t in r.turns),
    }


def render_report(results: list[ConvOutcome], mode: str) -> str:
    m = metrics(results)

    def pct(p):
        ok, n = p
        return f"{ok}/{n} ({(100 * ok / n):.0f}%)" if n else "—"

    lines = [
        "# Eval report",
        "",
        f"Mode: {mode} · frozen today {FROZEN_TODAY.isoformat()} (IST) · "
        f"{len(results)} conversations",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Conversations passed | {pct(m['conversations_passed'])} |",
        f"| Tool selection accuracy | {pct(m['tool_selection'])} |",
        f"| State accuracy | {pct(m['state'])} |",
        f"| Pricing exactness | {pct(m['pricing_exact'])} |",
        f"| Next-action accuracy | {pct(m['next_action'])} |",
        f"| Grounding checks passed | {pct(m['grounding'])} |",
        f"| Content rules passed | {pct(m['content'])} |",
        f"| Hallucinations in sent replies | {m['hallucinations']} |",
        "",
        "| # | Conversation | Result |",
        "|---|---|---|",
    ]
    for r in results:
        res = "PASS" if r.passed else ("ERROR: " + r.error if r.error else "FAIL")
        lines.append(f"| {r.conv.id} | {r.conv.title} | {res} |")
    lines.append("")
    for r in results:
        lines.append(f"## {r.conv.id} · {r.conv.title} — {'PASS' if r.passed else 'FAIL'}")
        if r.error:
            lines.append(f"- error: {r.error}")
        for i, t in enumerate(r.turns, 1):
            lines.append(f"- **T{i}** guest: {t.say}")
            lines.append(f"  - route `{t.route}` · next `{t.next_action}` · tools {t.tools}")
            lines.append(f"  - reply: {t.reply[:240].replace(chr(10), ' ')}")
            bad = [c for c in t.checks if not c.ok]
            for c in bad:
                lines.append(f"  - ❌ {c.kind}: {c.detail}")
        lines.append("")
    return "\n".join(lines)


def save_fixture(conv_id: str, calls: list[dict]) -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    fixture_path(conv_id).write_text(
        json.dumps({"frozen_today": FROZEN_TODAY.isoformat(), "calls": calls}, indent=1,
                   ensure_ascii=False) + "\n"
    )  # fmt: skip


def load_fixture(conv_id: str) -> list[dict] | None:
    p = fixture_path(conv_id)
    return json.loads(p.read_text())["calls"] if p.exists() else None
