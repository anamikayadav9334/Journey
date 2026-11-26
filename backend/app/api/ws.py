"""WebSockets (section 18): /ws/chat/{session_id} for guests, /ws/admin for the dashboard.

Guest protocol
  client -> {type:"guest_message", client_msg_id, text, image_id?, voice?}
            {type:"action", client_msg_id, action, payload} · {type:"ping"}
  server -> ack · typing · queued{eta_s} · assistant_message · state · ads · error · pong
Turns run as tasks so pings keep flowing; the pipeline's per-session lock keeps order.
A repeated client_msg_id is acknowledged again but never processed twice.
"""

import asyncio
import uuid
from collections import OrderedDict

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.errors import ApiError
from app.api.state import AppState

router = APIRouter()
log = structlog.get_logger()
SEEN_IDS = 200
ACTIONS = {"hold", "pay", "select_option", "add_addon", "remove_addon"}


async def _send(ws: WebSocket, msg: dict) -> None:
    try:
        await ws.send_json(msg)
    except Exception:
        pass  # socket closed mid-turn: the result is persisted; GET /sessions/{id} recovers it


async def _turn(st: AppState, ws: WebSocket, sid: uuid.UUID, msg: dict) -> None:
    kind = msg["type"]
    text = (msg.get("text") or "").strip() if kind == "guest_message" else None
    action = None
    if kind == "action":
        action = {"action": msg.get("action"), "payload": msg.get("payload") or {}}
    try:
        now = st.services.clock()
        if kind == "guest_message" and not text and not msg.get("image_id"):
            raise ApiError("VALIDATION", "Message is empty.")
        if kind == "action" and action["action"] not in ACTIONS:
            raise ApiError("VALIDATION", "Unknown action.")
        st.guard.check_message(sid, text, now)
        await st.guard.ensure_active(sid, now)
        await _send(ws, {"type": "ack", "client_msg_id": msg["client_msg_id"]})
        await _send(ws, {"type": "typing"})

        async def queued(eta: float) -> None:
            await _send(ws, {"type": "queued", "eta_s": round(eta, 1)})

        r = await st.pipeline.handle(
            sid,
            text=text,
            action=action,
            image_id=msg.get("image_id"),
            on_queued=queued,
            voice=bool(msg.get("voice")),
        )
        if r.text:
            await st.registry.to_session(
                sid,
                {
                    "type": "assistant_message",
                    "turn_id": r.turn_id,
                    "text": r.text,
                    "cards": r.cards,
                    "chips": r.chips,
                    "tools": r.tools,
                },
            )
        await st.registry.to_session(sid, {"type": "state", "state": r.state})
        await st.registry.to_session(sid, {"type": "ads", "ads": r.ads})
        await st.registry.to_admins(
            {
                "type": "session_updated",
                "session_id": str(sid),
                "stage": r.state.get("stage"),
                "route": r.route,
            }
        )
        if r.handoff and r.handoff.get("created"):
            await st.registry.to_admins(
                {
                    "type": "new_handoff",
                    "session_id": str(sid),
                    "handoff_id": r.handoff["handoff_id"],
                }
            )
        if r.route == "human":
            await st.registry.to_admins(
                {"type": "guest_message", "session_id": str(sid), "text": text}
            )
    except ApiError as e:
        await _send(
            ws,
            {
                "type": "error",
                "code": e.code,
                "message": e.message,
                "client_msg_id": msg.get("client_msg_id"),
            },
        )
    except LookupError:
        await _send(
            ws, {"type": "error", "code": "NOT_FOUND", "message": "Chat session not found."}
        )
    except Exception:
        log.exception("turn_failed", session_id=str(sid))
        await _send(
            ws,
            {
                "type": "error",
                "code": "INTERNAL",
                "message": "Something went wrong. Please try again.",
                "client_msg_id": msg.get("client_msg_id"),
            },
        )


@router.websocket("/ws/chat/{session_id}")
async def chat(ws: WebSocket, session_id: str) -> None:
    st: AppState | None = getattr(ws.app.state, "journey", None)
    await ws.accept()
    try:
        sid = uuid.UUID(session_id)
        if st is None:
            raise ApiError("INTERNAL", "Database is not configured.")
        await st.guard.ensure_active(sid, st.services.clock())
    except (ValueError, ApiError) as e:
        code = e.code if isinstance(e, ApiError) else "NOT_FOUND"
        await _send(
            ws,
            {
                "type": "error",
                "code": code,
                "message": getattr(e, "message", "Chat session not found."),
            },
        )
        await ws.close(code=4404 if code == "NOT_FOUND" else 4429)
        return
    st.registry.add_guest(sid, ws)
    seen: OrderedDict[str, None] = OrderedDict()
    tasks: set[asyncio.Task] = set()
    try:
        while True:
            msg = await ws.receive_json()
            if not isinstance(msg, dict):
                await _send(ws, {"type": "error", "code": "VALIDATION", "message": "Bad message."})
                continue
            kind = msg.get("type")
            if kind == "ping":
                await _send(ws, {"type": "pong"})
                continue
            if kind not in ("guest_message", "action"):
                await _send(ws, {"type": "error", "code": "VALIDATION", "message": "Unknown type."})
                continue
            cid = str(msg.get("client_msg_id") or "")
            if not cid:
                await _send(
                    ws,
                    {
                        "type": "error",
                        "code": "VALIDATION",
                        "message": "client_msg_id is required.",
                    },
                )
                continue
            if cid in seen:  # retry after reconnect / double send: never process twice
                await _send(ws, {"type": "ack", "client_msg_id": cid, "duplicate": True})
                continue
            seen[cid] = None
            if len(seen) > SEEN_IDS:
                seen.popitem(last=False)
            t = asyncio.create_task(_turn(st, ws, sid, msg))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("ws_chat_error", session_id=session_id)
    finally:
        st.registry.remove_guest(sid, ws)
        # running turns finish and persist on their own (never cut a turn in half)


@router.websocket("/ws/admin")
async def admin(ws: WebSocket) -> None:
    st: AppState | None = getattr(ws.app.state, "journey", None)
    await ws.accept()
    if st is None:
        await ws.close(code=4500)
        return
    st.registry.admins.add(ws)
    try:
        while True:
            msg = await ws.receive_json()
            if isinstance(msg, dict) and msg.get("type") == "ping":
                await _send(ws, {"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        st.registry.admins.discard(ws)
