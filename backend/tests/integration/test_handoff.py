"""Phase 8: escalate -> new_handoff -> take over (passcode) -> staff chat with the AI
bypassed -> hand back -> AI resumes; and the 2-minute timeout."""

import pytest
from fastapi.testclient import TestClient

from app.api.admin import expire_handoffs
from app.config import Settings
from app.llm.budget import DailyBudget
from app.llm.client import LLMClient
from app.llm.limiter import Limiter
from app.main import create_app
from tests.fakes import ScriptedLLM, U

PASS = {"x-admin-passcode": "test-pass"}


def make_client(test_db_url, passcode="test-pass"):
    backend = ScriptedLLM()

    def llm_factory(_sm):
        return LLMClient(
            backend,
            models={"understand": "u", "respond": "r"},
            fallback_model=None,
            limiter=Limiter({}, default_rpm=1000),
            budget=DailyBudget(None, 10**9),
            call_timeout_s=30,
        )

    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=test_db_url,
        turn_timeout_s=120,
        tool_timeout_s=60,
        admin_passcode=passcode,
        staff_name="Priya from Journey",
    )
    app = create_app(settings=settings, llm_factory=llm_factory, background=False)
    return TestClient(app), backend


@pytest.fixture
def c(clean_db, test_db_url):
    client, backend = make_client(test_db_url)
    with client:
        client.backend = backend
        yield client


def new_session(c):
    r = c.post("/api/sessions")
    assert r.status_code == 201
    return r.json()["session_id"]


def turn(ws, text, cid):
    ws.send_json({"type": "guest_message", "client_msg_id": cid, "text": text})
    got = []
    while True:
        m = ws.receive_json()
        got.append(m)
        if m["type"] in ("ads", "error"):
            return got


def until(ws, type_):
    while True:
        m = ws.receive_json()
        if m["type"] == type_:
            return m


def texts(msgs):
    return [m["text"] for m in msgs if m["type"] == "assistant_message"]


def ask_for_human(c, ws, cid="h1"):
    c.backend.understand.append(U("human", wants_human=True))
    return turn(ws, "I want to talk to a person", cid)


def test_writes_need_the_passcode(c):
    sid = new_session(c)
    for path in ("takeover", "handback"):
        r = c.post(f"/api/admin/sessions/{sid}/{path}")
        assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
        r = c.post(f"/api/admin/sessions/{sid}/{path}", headers={"x-admin-passcode": "nope"})
        assert r.status_code == 401
    r = c.post(f"/api/admin/sessions/{sid}/message", json={"text": "hi"})
    assert r.status_code == 401
    # reads stay open (D11)
    assert c.get("/api/admin/handoffs").status_code == 200


def test_no_passcode_configured_means_writes_disabled(clean_db, test_db_url):
    client, _ = make_client(test_db_url, passcode="")
    with client:
        sid = new_session(client)
        r = client.post(f"/api/admin/sessions/{sid}/takeover", headers={"x-admin-passcode": ""})
        assert r.status_code == 401


def test_full_takeover_flow(c):
    sid = new_session(c)
    with c.websocket_connect("/ws/admin") as admin, c.websocket_connect(f"/ws/chat/{sid}") as ws:
        got = ask_for_human(c, ws)
        assert texts(got) == ["I've asked our team to join. Usually within 2 minutes."]
        nh = until(admin, "new_handoff")
        assert nh["session_id"] == sid

        q = c.get("/api/admin/handoffs").json()["handoffs"]
        assert len(q) == 1 and q[0]["status"] == "waiting"
        assert q[0]["reason"] == "asked_for_human" and q[0]["summary"]["stage"] == "discover"
        row = next(
            s for s in c.get("/api/admin/sessions").json()["sessions"] if s["session_id"] == sid
        )
        assert row["handoff"]["status"] == "waiting"

        # asking again doesn't open a second handoff
        ask_for_human(c, ws, "h2")
        assert len(c.get("/api/admin/handoffs").json()["handoffs"]) == 1

        r = c.post(f"/api/admin/sessions/{sid}/takeover", headers=PASS)
        assert r.status_code == 200 and r.json()["status"] == "active"
        assert until(ws, "staff_joined")["name"] == "Priya from Journey"
        assert c.get(f"/api/sessions/{sid}").json()["staff_name"] == "Priya from Journey"
        # a second takeover is refused
        assert c.post(f"/api/admin/sessions/{sid}/takeover", headers=PASS).status_code == 422

        # guest talks: the AI stays silent (no LLM call scripted -> would fail if called)
        got = turn(ws, "my booking is wrong", "g1")
        assert texts(got) == []
        fwd = until(admin, "guest_message")
        assert fwd["text"] == "my booking is wrong" and fwd["session_id"] == sid

        r = c.post(
            f"/api/admin/sessions/{sid}/message", headers=PASS, json={"text": "Hi, Priya here"}
        )
        assert r.status_code == 200
        m = until(ws, "staff_message")
        assert m["text"] == "Hi, Priya here" and m["name"] == "Priya from Journey"
        assert (
            c.post(
                f"/api/admin/sessions/{sid}/message", headers=PASS, json={"text": " "}
            ).status_code
            == 422
        )

        assert c.post(f"/api/admin/sessions/{sid}/handback", headers=PASS).status_code == 200
        until(ws, "staff_left")
        assert c.get("/api/admin/handoffs").json()["handoffs"] == []

        # AI is back, same trip state
        c.backend.understand.append(U("greeting"))
        got = turn(ws, "thanks", "g2")
        assert len(texts(got)) == 1

    s = c.get(f"/api/sessions/{sid}").json()
    assert s["mode"] == "ai" and s["staff_name"] is None
    roles = [(m["role"], m["text"]) for m in s["messages"]]
    assert ("system", "Priya from Journey joined the chat.") in roles
    assert ("staff", "Hi, Priya here") in roles
    assert ("system", "Journey is back to help you.") in roles
    staff = next(m for m in s["messages"] if m["role"] == "staff")
    assert staff["payload"]["staff_name"] == "Priya from Journey"
    types = {e["type"] for e in c.get(f"/api/admin/events?session_id={sid}").json()["events"]}
    assert {
        "handoff_requested",
        "handoff_created",
        "handoff_taken",
        "staff_message",
        "handoff_closed",
    } <= types
    tools = [
        e["data"]["tool"]
        for e in c.get(f"/api/admin/events?session_id={sid}&type=tool_call").json()["events"]
    ]
    assert "escalate_to_human" in tools


def test_staff_message_needs_takeover_and_handback_needs_staff(c):
    sid = new_session(c)
    r = c.post(f"/api/admin/sessions/{sid}/message", headers=PASS, json={"text": "hello"})
    assert r.status_code == 422
    assert c.post(f"/api/admin/sessions/{sid}/handback", headers=PASS).status_code == 422
    # staff may also join a chat proactively (no waiting handoff)
    assert c.post(f"/api/admin/sessions/{sid}/takeover", headers=PASS).status_code == 200
    assert c.get("/api/admin/handoffs").json()["handoffs"][0]["reason"] == "staff_initiated"


def test_unknown_session_takeover_404(c):
    import uuid

    r = c.post(f"/api/admin/sessions/{uuid.uuid4()}/takeover", headers=PASS)
    assert r.status_code == 404


def test_waiting_handoff_times_out(c):
    sid = new_session(c)
    with c.websocket_connect("/ws/admin") as admin, c.websocket_connect(f"/ws/chat/{sid}") as ws:
        ask_for_human(c, ws)
        st = c.app.state.journey
        assert c.portal.call(expire_handoffs, st, 120) == 0  # not yet 2 minutes
        assert c.portal.call(expire_handoffs, st, 0) == 1
        m = until(ws, "assistant_message")
        assert m["text"] == "Our team will call you at +91 900XXXXX01."
        upd = until(admin, "session_updated")
        while upd.get("handoff_status") != "timed_out":
            upd = until(admin, "session_updated")
    assert c.get("/api/admin/handoffs").json()["handoffs"] == []
    msgs = c.get(f"/api/sessions/{sid}").json()["messages"]
    assert msgs[-1]["text"] == "Our team will call you at +91 900XXXXX01."
