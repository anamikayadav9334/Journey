"""One guest turn, end to end (section 7.2):

lock -> load -> route -> [understand -> merge+validate -> plan -> tools -> facts ->
respond -> grounding] -> persist (one transaction) -> result.

The LLM understands and writes; code decides and computes (D1).
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import func, select, text

from app.core import ads as ads_mod
from app.core import state as state_mod
from app.core import templates
from app.core.actions import ExecCtx, execute
from app.core.facts import trip_fact
from app.core.planner import Plan, named_place, plan
from app.core.respond import respond
from app.core.router import Route, choose_route
from app.core.understand import understand
from app.core.vision import describe_image
from app.llm.client import LLMUnavailable
from app.models import Event, Message, Session, TripStateRow
from app.models import Image as ImageRow
from app.schemas.understand import Reference, UnderstandResult
from app.services.audit import add_event
from app.services.images import image_path
from app.services.runtime import Services
from app.tools.base import ToolContext

log = structlog.get_logger()
HISTORY = 6
PERSIST_RESERVE_S = 1.0  # leave time to save the turn
HARD_GUARD_S = 3.0


@dataclass
class TurnResult:
    turn_id: str
    route: str
    text: str
    chips: list[str]
    cards: list[dict]
    state: dict
    trace: dict[str, Any] = field(default_factory=dict)
    handoff: dict | None = None  # tool 8 opened a handoff -> push new_handoff to admins
    ads: list[dict] = field(default_factory=list)  # sponsored panel + upsells (section 16)

    @property
    def tools(self) -> list[str]:
        """Tool names used this turn (shown as small chips under the reply)."""
        return list(dict.fromkeys(t["tool"] for t in self.trace.get("tools", [])))


class Pipeline:
    def __init__(self, services: Services):
        self.s = services
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}

    def _lock(self, session_id: uuid.UUID) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    # ------------------------------------------------------------ load / persist

    async def _load(self, session_id: uuid.UUID):
        async with self.s.sm() as db:
            sess = await db.get(Session, session_id)
            if sess is None:
                raise LookupError("session not found")
            row = await db.get(TripStateRow, session_id)
            msgs = (
                await db.scalars(
                    select(Message)
                    .where(Message.session_id == session_id)
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(HISTORY)
                )
            ).all()
            shown = dict(
                (
                    await db.execute(
                        select(Event.data["slug"].astext, func.count())
                        .where(Event.session_id == session_id, Event.type == "ad_shown")
                        .group_by(text("1"))
                    )
                ).all()
            )
        st = state_mod.TripState.model_validate(row.state) if row else state_mod.TripState()
        version = row.version if row else 0
        history = [{"role": m.role, "text": m.text} for m in reversed(msgs)]
        prev_guest = next((m for m in msgs if m.role == "guest"), None)
        prev_frustrated = bool(
            prev_guest and (prev_guest.payload or {}).get("sentiment") == "frustrated"
        )
        return sess, st, version, history, prev_frustrated, shown

    async def _persist(
        self,
        session_id,
        turn_id,
        old_version,
        new_state,
        guest_text,
        guest_payload,
        result: TurnResult,
        events: list[dict],
    ) -> None:
        new_state.version = old_version + 1
        async with self.s.sm() as db, db.begin():
            row = await db.get(TripStateRow, session_id, with_for_update=True)
            data = new_state.model_dump(mode="json")
            if row is None:
                db.add(TripStateRow(session_id=session_id, state=data, version=new_state.version))
            else:
                row.state, row.version = data, new_state.version
            sess = await db.get(Session, session_id)
            sess.last_active_at = self.s.clock()
            if guest_text is not None:
                db.add(
                    Message(
                        session_id=session_id,
                        turn_id=turn_id,
                        role="guest",
                        text=guest_text,
                        payload=guest_payload,
                    )
                )
            if result.text:
                db.add(
                    Message(
                        session_id=session_id,
                        turn_id=turn_id,
                        role="assistant",
                        text=result.text,
                        payload={
                            "chips": result.chips,
                            "cards": result.cards,
                            "route": result.route,
                            "tools": result.tools,
                        },
                    )
                )
            for e in events:
                e = {k: v for k, v in e.items() if k not in ("session_id", "turn_id")}
                add_event(db, session_id=session_id, turn_id=turn_id, **e)

    # ------------------------------------------------------------ the turn

    async def handle(
        self,
        session_id: uuid.UUID,
        *,
        text: str | None = None,
        action: dict | None = None,
        image_id: str | None = None,
        on_queued=None,
        voice: bool = False,
    ) -> TurnResult:
        async with self._lock(session_id):
            started = time.perf_counter()
            turn_id = uuid.uuid4()
            sess, st, version, history, prev_frustrated, ads_shown = await self._load(session_id)
            trace: dict[str, Any] = {"turn_id": str(turn_id), "spans": []}
            events: list[dict] = []
            if text is not None:
                events.append(
                    {
                        "type": "guest_message",
                        "actor": "guest",
                        "data": {"chars": len(text), "action": action, "voice": voice},
                    }
                )
            degraded = self.s.llm is None or await self.s.llm.unavailable()
            route, faq_hit = choose_route(
                session_mode=sess.mode,
                message=text,
                action=action,
                image_id=image_id,
                degraded=degraded,
                faq=self.s.faq,
            )
            trace["route"] = route.value
            guest_payload: dict[str, Any] = {}
            new_state = st
            budget = (
                self.s.settings.image_turn_timeout_s
                if route is Route.IMAGE
                else self.s.settings.turn_timeout_s
            )
            trace["deadline"] = time.monotonic() + budget - PERSIST_RESERVE_S
            try:
                # LLM steps respect the deadline themselves (templates from computed facts);
                # this outer guard only catches something truly stuck.
                async with asyncio.timeout(budget + HARD_GUARD_S):
                    result, new_state, guest_payload = await self._process(
                        route,
                        faq_hit,
                        session_id,
                        turn_id,
                        st,
                        history,
                        text or "",
                        action,
                        prev_frustrated,
                        trace,
                        events,
                        on_queued,
                        image_id,
                    )
            except TimeoutError:
                new_state = st  # state unchanged on timeout
                result = TurnResult(
                    str(turn_id),
                    route.value,
                    templates.FIXED["timeout"],
                    [],
                    [],
                    st.model_dump(mode="json"),
                )
                events.append({"type": "error", "data": {"error": "turn_timeout"}})
            if sess.mode == "ai" and route is not Route.HUMAN:
                result.ads = await self._ads(new_state, ads_shown, events)
            result.trace = trace
            trace["total_ms"] = int((time.perf_counter() - started) * 1000)
            trace.pop("deadline", None)
            events.append(
                {
                    "type": "turn_trace",
                    "actor": "system",
                    "latency_ms": trace["total_ms"],
                    "data": trace,
                }
            )
            events.append(
                {
                    "type": "reply",
                    "actor": "bot",
                    "latency_ms": trace["total_ms"],
                    "data": {
                        "route": route.value,
                        "source": trace.get("reply_source"),
                        "chars": len(result.text),
                    },
                }
            )
            await self._persist(
                session_id, turn_id, version, new_state, text, guest_payload, result, events
            )
            result.state = new_state.model_dump(mode="json")
            return result

    async def _process(
        self,
        route,
        faq_hit,
        session_id,
        turn_id,
        st,
        history,
        text,
        action,
        prev_frustrated,
        trace,
        events,
        on_queued,
        image_id=None,
    ):
        s = self.s
        catalog = await s.catalog.get()
        now = s.clock()
        tools_ctx = ToolContext(
            sessionmaker=s.sm,
            catalog=s.catalog,
            availability=s.availability,
            session_id=session_id,
            turn_id=turn_id,
            tax_rate_pct=s.settings.tax_rate_pct,
            quote_ttl_min=s.settings.quote_ttl_min,
            hold_ttl_hours=s.settings.hold_ttl_hours,
            timeout_s=s.settings.tool_timeout_s,
            clock=s.clock,
            pending_events=events,
        )
        new_state = st.model_copy(deep=True)
        ctx = ExecCtx(tools_ctx, catalog, new_state, tools_ctx.today(), now)

        def done(text_, chips, source, p: Plan | None = None):
            trace["reply_source"] = source
            trace["tools"] = ctx.tool_log
            if p:
                trace["plan"] = {
                    "next_action": p.next_action,
                    "rule": p.rule,
                    "ask_slot": p.ask_slot,
                }
            return TurnResult(
                str(turn_id), route.value, text_, chips[:4], ctx.cards, {}, handoff=ctx.handoff
            )

        if route is Route.HUMAN:
            # Phase 8: forwarded to staff; the AI stays silent.
            return done("", [], "human"), new_state, {}

        if route is Route.FAQ:
            ctx.facts.add("trip", **trip_fact(new_state))
            ctx.facts.add("faq", question=faq_hit.question, answer=faq_hit.answer)
            trace["faq"] = faq_hit.slug
            return done(faq_hit.answer, [], "faq"), new_state, {"faq": faq_hit.slug}

        if route is Route.ACTION:
            p = self._action_plan(action, new_state, catalog)
            trace["action"] = action
            await execute(ctx, p)
            reply = templates.render(ctx.reply_hint, ctx.facts, new_state.language)
            return done(reply, ctx.chips, "template", p), new_state, {"action": action}

        if route is Route.DEGRADED:
            # No LLM (budget/breaker): guide with templates + chips.
            p = (
                Plan("ask_slot", "degraded", ask_slot=new_state.missing[0])
                if new_state.missing
                else Plan("degraded", "degraded")
            )
            await execute(ctx, p)
            hint = ctx.reply_hint if p.next_action == "ask_slot" else "degraded"
            reply = templates.render(hint, ctx.facts, new_state.language)
            trace["degraded"] = True
            return done(reply, ctx.chips, "template", p), new_state, {}

        # ---------------- IMAGE route: vision first (LLM describes; tool 7 matches in code)
        image_tags = None
        guest_extra: dict = {}
        if route is Route.IMAGE:
            vr, url = await self._describe_image(session_id, turn_id, image_id, trace)
            guest_extra = {"image_id": str(image_id), "image_url": url}
            if vr is None:
                return (
                    done(templates.FIXED["image_unreadable"], [], "template"),
                    new_state,
                    guest_extra,
                )
            image_tags = vr.tags

        # ---------------- NORMAL route (also the rest of the IMAGE route)
        if route is Route.IMAGE and not text.strip():
            ur = UnderstandResult(intent="search")  # photo only: nothing to extract, skip a call
            trace["understand"] = {"skipped": "photo_only"}
        else:
            t0 = time.perf_counter()
            try:
                u = await understand(
                    s.llm,
                    catalog=catalog,
                    amenity_vocab=s.amenity_vocab,
                    state=st,
                    history=history,
                    message=text,
                    session_id=session_id,
                    turn_id=turn_id,
                    on_queued=on_queued,
                    deadline=trace["deadline"],
                    image_tags=image_tags,
                )
            except LLMUnavailable as e:
                trace["understand"] = {"error": e.reason}
                # The guest was clear; our AI service wasn't available -> say so, ask to resend.
                if e.reason == "rate_limited":
                    events.append({"type": "rate_limited", "data": {"step": "understand"}})
                return done(templates.FIXED["busy"], [], "template"), new_state, guest_extra
            trace["understand"] = {
                "ms": int((time.perf_counter() - t0) * 1000),
                "model": u.model,
                "repaired": u.repaired,
                "error": u.error,
                "result": u.result.model_dump(mode="json") if u.result else None,
            }
            if u.result is None:
                return done(templates.FIXED["clarify"], [], "template"), new_state, guest_extra
            ur = u.result
        guest_payload = {
            "intent": ur.intent,
            "sentiment": ur.sentiment,
            "language": ur.language,
            **guest_extra,
        }

        merged = state_mod.merge(
            st, ur.deltas, ur.date_expressions, today=ctx.today, amenity_vocab=set(s.amenity_vocab)
        )
        new_state = merged.state
        new_state.language = ur.language
        if not (new_state.destination.region or new_state.destination.area):
            # "Garden Suite at Casa Azul": the name tells us where (code, not the LLM)
            pid, rid = named_place(catalog, ur, text)
            if pid is not None:
                prop = catalog.properties[pid]
                new_state.destination.region = prop.region
                new_state.destination.area = prop.area
                new_state.selected.property_id = pid
                if rid is not None:
                    new_state.selected.room_type_id = rid
                    ur.reference = Reference(
                        type="named", value=f"{prop.name} {catalog.rooms[rid].name}"
                    )
                state_mod.derive(new_state)
                merged.changed.append("destination")
                trace["named_place"] = {"property_id": pid, "room_type_id": rid}
        ctx.state = new_state
        room_limits, min_stay = None, None
        if new_state.selected.room_type_id:
            r = catalog.rooms[new_state.selected.room_type_id]
            room_limits = state_mod.RoomLimits(r.id, r.capacity_adults, r.capacity_total)
            min_stay = catalog.properties[r.property_id].min_stay
        elif new_state.selected.property_id in catalog.properties:
            min_stay = catalog.properties[new_state.selected.property_id].min_stay
        issues = merged.issues + state_mod.validate(
            new_state, today=ctx.today, room=room_limits, min_stay=min_stay
        )
        trace["merge"] = {
            "changed": merged.changed,
            "ignored": merged.ignored,
            "issues": [i.model_dump() for i in issues],
        }
        events.append(
            {
                "type": "state_delta",
                "data": {"changed": merged.changed, "ignored": len(merged.ignored)},
            }
        )

        p = plan(
            ur,
            new_state,
            issues,
            catalog=catalog,
            message=text,
            prev_frustrated=prev_frustrated,
            now=now,
            destination_changed=any(c.startswith("destination") for c in merged.changed),
            has_image=route is Route.IMAGE,
        )
        if p.next_action == "identify_image":
            p.params["image_id"] = str(image_id)
        events.append({"type": "plan", "data": {"next_action": p.next_action, "rule": p.rule}})
        if p.next_action == "escalate":
            events.append({"type": "handoff_requested", "data": p.params})
        await execute(ctx, p)
        if p.next_action == "escalate":
            # Fixed wording (17.2): nothing for the LLM to add, and it can't over-promise.
            ok = bool(ctx.handoff)
            reply = templates.FIXED["escalate"] if ok else templates.FIXED["escalate_failed"]
            return done(reply, [], "template", p), new_state, guest_payload

        hint = ctx.reply_hint
        t1 = time.perf_counter()
        out = await respond(
            s.llm,
            facts=ctx.facts,
            plan=p,
            hint=hint,
            suggested_chips=ctx.chips,
            language=new_state.language,
            history=history,
            message=text,
            catalog=catalog,
            amenity_vocab=s.amenity_vocab,
            session_id=session_id,
            turn_id=turn_id,
            on_queued=on_queued,
            deadline=trace["deadline"],
            # rule 7: experiences/add-on deals are ads, never part of the AI's words. (Property
            # ads name real properties; rule 2 already demands those be in FACTS.)
            sponsored_titles=[ad.title for ad in catalog.ads if ad.kind != "property"],
        )
        trace["respond"] = {
            "ms": int((time.perf_counter() - t1) * 1000),
            "source": out.source,
            "violations": out.violations,
            "error": out.error,
        }
        trace["facts"] = ctx.facts.items
        events.append(
            {
                "type": "grounding_check",
                "data": {
                    "passed": out.source != "template" or not out.violations,
                    "source": out.source,
                    "violations": out.violations,
                },
            }
        )
        return done(out.text, out.chips, out.source, p), new_state, guest_payload

    async def _ads(self, state, shown: dict[str, int], events: list[dict]) -> list[dict]:
        """Rules engine (no LLM). Never fails a turn: an error just means no panel."""
        try:
            catalog = await self.s.catalog.get()
            items = ads_mod.panel(catalog, state, shown)
        except Exception:
            log.exception("ads_failed")
            return []
        for a in items:
            if a["sponsored"]:
                events.append(
                    {
                        "type": "ad_shown",
                        "actor": "system",
                        "data": {
                            "ad_id": a["id"],
                            "slug": a["slug"],
                            "rule_id": a["rule_id"],
                            "reason": a["reason"],
                        },
                    }
                )
        return items

    async def _describe_image(self, session_id, turn_id, image_id, trace):
        """Vision step: describe the photo once and store it on the image row.
        -> (VisionResult | None, image url). None = couldn't look (LLM down / unreadable)."""
        async with self.s.sm() as db:
            row = await db.get(ImageRow, uuid.UUID(str(image_id)))
        if row is None or row.session_id != session_id:
            raise LookupError("image not found")
        url = f"/static/uploads/{row.path}"
        if self.s.llm is None:
            trace["vision"] = {"error": "no_llm"}
            return None, url
        data = image_path(row.path).read_bytes()
        t0 = time.perf_counter()
        try:
            vr, version = await describe_image(
                self.s.llm,
                data,
                row.mime,
                session_id=session_id,
                turn_id=turn_id,
                deadline=trace["deadline"],
            )
        except LLMUnavailable as e:
            trace["vision"] = {"error": e.reason}
            return None, url
        trace["vision"] = {
            "ms": int((time.perf_counter() - t0) * 1000),
            "prompt_version": version,
            "result": vr.model_dump() if vr else None,
        }
        if vr is None:
            return None, url
        async with self.s.sm() as db, db.begin():
            row = await db.get(ImageRow, row.id, with_for_update=True)
            row.tags = {"tags": vr.tags, "is_property_photo": vr.is_property_photo}
            row.ocr_text = vr.ocr_text
        return vr, url

    def _action_plan(self, action: dict, state, catalog) -> Plan:
        kind, payload = action.get("action"), action.get("payload") or {}
        if (
            kind == "hold"
            and state.quote
            and payload.get("quote_id") in (None, state.quote.quote_id)
        ):
            return Plan("create_hold", "action", params={"quote_id": state.quote.quote_id})
        if kind == "select_option" and payload.get("room_type_id") in catalog.rooms:
            return Plan("select_option", "action", params={"room_type_id": payload["room_type_id"]})
        if kind in ("add_addon", "remove_addon") and payload.get("slug"):
            slug = payload["slug"]
            if kind == "add_addon" and slug not in state.addons:
                state.addons.append(slug)
            if kind == "remove_addon" and slug in state.addons:
                state.addons.remove(slug)
            state.quote = None
            return (
                Plan("reprice", "action")
                if state.selected.room_type_id and not state.missing
                else Plan("ask_slot", "action", ask_slot=(state.missing or ["dates"])[0])
            )
        return (
            Plan("present_quote", "action")
            if state.quote
            else Plan("ask_slot", "action", ask_slot=(state.missing or ["destination"])[0])
        )
