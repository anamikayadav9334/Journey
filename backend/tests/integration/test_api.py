"""REST + WebSocket APIs through the real app (lifespan, routers, guard, registry), with the
test DB and a scripted fake LLM. The app runs in TestClient's own event loop."""

import re
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.dates import next_weekend, today_ist
from app.llm.budget import DailyBudget
from app.llm.client import LLMClient
from app.llm.limiter import Limiter
from app.main import create_app
from tests.fakes import ScriptedLLM, U
from tests.support import plain_weekend


@pytest.fixture
def app_env(clean_db, test_db_url):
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
        session_cap=5,
    )
    app = create_app(settings=settings, llm_factory=llm_factory, background=False)
    with TestClient(app) as client:
        client.backend = backend
        yield client


def new_session(c, ip="10.0.0.1"):
    r = c.post("/api/sessions", headers={"x-forwarded-for": ip})
    assert r.status_code == 201, r.text
    return r.json()["session_id"]


def turn(ws, text, cid):
    """Send one guest message; collect server messages until the 'ads' frame (end of turn)."""
    ws.send_json({"type": "guest_message", "client_msg_id": cid, "text": text})
    got = []
    while True:
        m = ws.receive_json()
        got.append(m)
        if m["type"] in ("ads", "error"):
            return got


def by_type(msgs, t):
    return [m for m in msgs if m["type"] == t]


# ---------------------------------------------------------------- sessions + limits


def test_create_and_fetch_session(app_env):
    c = app_env
    r = c.post("/api/sessions")
    body = r.json()
    assert r.status_code == 201
    assert body["demo_guest"] == {"name": "Demo Guest", "phone": "+91 90000 00001"}
    s = c.get(f"/api/sessions/{body['session_id']}").json()
    assert s["status"] == "active" and s["messages"] == [] and s["state"]["stage"] == "discover"


def test_error_envelopes(app_env):
    c = app_env
    r = c.get(f"/api/sessions/{uuid.uuid4()}")
    assert r.status_code == 404 and r.json() == {
        "error": {"code": "NOT_FOUND", "message": "Chat session not found."}
    }
    r = c.get("/api/sessions/not-a-uuid")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION"


def test_session_cap_demo_full(app_env):
    for i in range(5):
        new_session(app_env, ip=f"10.0.1.{i}")
    r = app_env.post("/api/sessions", headers={"x-forwarded-for": "10.0.2.1"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "DEMO_FULL"


def test_per_ip_limit(app_env):
    for _ in range(3):
        new_session(app_env, ip="10.9.9.9")
    r = app_env.post("/api/sessions", headers={"x-forwarded-for": "10.9.9.9"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"


# ---------------------------------------------------------------- properties


def test_properties_list_and_detail(app_env):
    c = app_env
    props = c.get("/api/properties").json()["properties"]
    assert len(props) == 6
    casa = next(p for p in props if p["slug"] == "casa-azul-villas")
    assert casa["from_price_paise"] == 890_000

    d = c.get("/api/properties/casa-azul-villas").json()  # default: next weekend, 2 guests
    rooms = {r["slug"]: r for r in d["rooms"]}
    assert rooms["family-pool-villa"]["available"] is False  # planted sold-out
    assert rooms["private-pool-villa"]["available"] is True
    assert d["policies"]["pets"] == "Pets are not allowed."
    assert d["check_in"] == next_weekend(today_ist())[0].isoformat()

    fri, sun = plain_weekend(today_ist())
    d = c.get(f"/api/properties/casa-azul-villas?check_in={fri}&check_out={sun}&guests=5").json()
    rooms = {r["slug"]: r for r in d["rooms"]}
    assert rooms["private-pool-villa"]["rooms_total_paise"] == 3_700_000
    assert rooms["garden-suite"]["fits_guests"] is False

    assert c.get("/api/properties/nope").json()["error"]["code"] == "NOT_FOUND"
    past = fri - timedelta(days=400)
    r = c.get(f"/api/properties/casa-azul-villas?check_in={past}&check_out={past + timedelta(1)}")
    assert r.status_code == 422


# ---------------------------------------------------------------- websocket chat


def test_ws_protocol_dedupe_and_errors(app_env):
    c = app_env
    sid = new_session(c)
    c.backend.understand.append(U("greeting"))
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        msgs = turn(ws, "hi", "m1")
        assert [m["type"] for m in msgs] == ["ack", "typing", "assistant_message", "state", "ads"]
        assert msgs[0]["client_msg_id"] == "m1"
        assert msgs[2]["text"] and msgs[3]["state"]["missing"] == ["destination", "dates", "guests"]

        ws.send_json({"type": "guest_message", "client_msg_id": "m1", "text": "hi"})  # resend
        assert ws.receive_json() == {"type": "ack", "client_msg_id": "m1", "duplicate": True}

        err = turn(ws, "x" * 1001, "m2")[-1]
        assert (err["type"], err["code"]) == ("error", "VALIDATION")
        ws.send_json({"type": "guest_message", "text": "no id"})
        assert ws.receive_json()["code"] == "VALIDATION"

    s = c.get(f"/api/sessions/{sid}").json()  # reconnect path: transcript is all there
    assert [m["role"] for m in s["messages"]] == ["guest", "assistant"]
    assert len(c.backend.calls) == 2  # one understand + one respond: the resend was not reprocessed


def test_ws_unknown_session_closes(app_env):
    with app_env.websocket_connect(f"/ws/chat/{uuid.uuid4()}") as ws:
        assert ws.receive_json()["code"] == "NOT_FOUND"


def test_ws_booking_flow_then_rest_payment(app_env):
    c = app_env
    sid = new_session(c)
    fri, sun = plain_weekend(today_ist())
    wk = f"{fri:%-d %b} to {sun:%-d %b}"
    c.backend.understand.extend(
        [
            U(
                "search",
                [
                    ("set", "destination.region", "North Goa"),
                    ("set", "guests.adults", "3"),
                    ("add", "room_prefs", "private"),
                    ("add", "special_requests", "call me on 9876543210"),
                ],
                [("range", wk)],
            ),
            U("confirm_hold"),
        ]
    )
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        rec = turn(ws, f"villa north goa {wk}, 3 friends, private. call me on 9876543210", "a")
        cards = by_type(rec, "assistant_message")[0]["cards"]
        assert [x["title"] for x in cards][0] == "Casa Azul Villas · Private Pool Villa"
        hold_msgs = turn(ws, "yes hold it", "b")
        state = by_type(hold_msgs, "state")[0]["state"]
        hold_id = state["hold"]["hold_id"]

        h = c.get(f"/api/holds/{hold_id}").json()
        assert h["status"] == "active" and h["total_paise"] == 4_144_000

        r = c.post(f"/api/holds/{hold_id}/pay", json={"outcome": "fail"}).json()
        assert r["payment"] == "failed" and r["status"] == "active"  # eval 20: hold kept
        assert "didn't go through" in ws.receive_json()["text"]

        r = c.post(f"/api/holds/{hold_id}/pay", json={"outcome": "success"}).json()
        assert r["status"] == "paid" and re.fullmatch(r"JRN-[A-Z2-9]{6}", r["booking_reference"])
        pushed = [ws.receive_json(), ws.receive_json()]
        assert {m["type"] for m in pushed} == {"state", "assistant_message"}

    s = c.get(f"/api/sessions/{sid}").json()
    assert s["state"]["stage"] == "paid" and s["state"]["hold"]["status"] == "paid"
    assert c.post(f"/api/holds/{hold_id}/pay", json={"outcome": "maybe"}).status_code == 422

    # ---- audit: events for every turn, traces, PII masked
    ev = c.get(f"/api/admin/events?session_id={sid}&limit=200").json()["events"]
    types = {e["type"] for e in ev}
    assert {
        "session_created",
        "guest_message",
        "state_delta",
        "plan",
        "tool_call",
        "grounding_check",
        "reply",
        "turn_trace",
        "hold_created",
        "payment",
        "booking",
    } <= types
    assert sum(e["type"] == "turn_trace" for e in ev) == 2
    blob = str(ev)
    assert "9876543210" not in blob and "+91 987XXXXX10" in blob

    tr = c.get(f"/api/admin/sessions/{sid}/trace").json()["turns"]
    assert [t["plan"]["next_action"] for t in tr] == ["recommend", "create_hold"]
    assert all(t["tools"] for t in tr)

    m = c.get("/api/admin/metrics").json()
    assert m["funnel"]["paid"] >= 1 and m["funnel"]["hold"] >= 1
    assert m["median_reply_ms"] is not None
    sessions = c.get("/api/admin/sessions").json()["sessions"]
    assert any(x["session_id"] == sid and x["stage"] == "paid" for x in sessions)


def test_admin_ws_gets_session_updates(app_env):
    c = app_env
    sid = new_session(c)
    c.backend.understand.append(U("greeting"))
    with c.websocket_connect("/ws/admin") as admin, c.websocket_connect(f"/ws/chat/{sid}") as ws:
        turn(ws, "hello", "x1")
        upd = admin.receive_json()
        assert upd["type"] == "session_updated" and upd["session_id"] == sid


# ---------------------------------------------------------------- photos (Phase 7)


def jpeg(size=(900, 600)) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (40, 130, 110)).save(buf, "JPEG")
    return buf.getvalue()


def upload(c, sid, data=None, ctype="image/jpeg"):
    return c.post(
        f"/api/sessions/{sid}/images", content=data or jpeg(), headers={"content-type": ctype}
    )


def photo_turn(ws, image_id, cid, text=""):
    ws.send_json(
        {"type": "guest_message", "client_msg_id": cid, "text": text, "image_id": image_id}
    )
    got = []
    while True:
        m = ws.receive_json()
        got.append(m)
        if m["type"] in ("ads", "error"):
            return got


def test_image_upload_rules(app_env):
    c = app_env
    sid = new_session(c)
    r = upload(c, sid)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["url"].startswith(f"/static/uploads/{sid}/")
    served = c.get(body["url"])
    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert upload(c, sid, b"not an image", "text/plain").json()["error"]["code"] == "VALIDATION"
    for _ in range(4):
        assert upload(c, sid).status_code == 201
    r = upload(c, sid)  # 6th photo
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    assert upload(c, str(uuid.uuid4())).status_code == 404


def test_photo_exact_similar_none(app_env):
    """Eval 13: sign photo -> exact; generic pool villa -> similar; not a property -> none."""
    c = app_env
    sid = new_session(c)
    c.backend.vision.extend(
        [
            {"ocr_text": "CASA AZUL", "tags": ["villa", "pool"], "is_property_photo": True},
            {
                "ocr_text": "",
                "tags": ["villa", "private_pool", "pool", "garden"],
                "is_property_photo": True,
            },
            {"ocr_text": "", "tags": [], "is_property_photo": False},
        ]
    )
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        exact = photo_turn(ws, upload(c, sid).json()["image_id"], "p1")
        msg = by_type(exact, "assistant_message")[0]
        assert [x["match"] for x in msg["cards"]] == ["exact"]
        assert msg["cards"][0]["title"] == "Casa Azul Villas"
        state = by_type(exact, "state")[0]["state"]
        assert state["destination"] == {"region": "North Goa", "area": "Anjuna"}

        similar = photo_turn(ws, upload(c, sid).json()["image_id"], "p2")
        msg = by_type(similar, "assistant_message")[0]
        assert msg["cards"] and {x["match"] for x in msg["cards"]} == {"similar"}
        titles = {x["title"] for x in msg["cards"]}
        assert {"Casa Azul Villas", "Palm Shade Villa"} <= titles

        none = photo_turn(ws, upload(c, sid).json()["image_id"], "p3")
        msg = by_type(none, "assistant_message")[0]
        assert msg["cards"] == [] and "identify_property_from_image" in msg["tools"]

    # transcript keeps the photo with the guest's message
    s = c.get(f"/api/sessions/{sid}").json()
    guest = [m for m in s["messages"] if m["role"] == "guest"]
    assert all(m["payload"]["image_url"].startswith("/static/uploads/") for m in guest)
    # vision was an LLM step (not inside the 3 s tool), and photo-only turns skipped understand
    assert c.backend.calls.count("vision") == 3 and "understand" not in c.backend.calls


def test_photo_with_full_trip_is_priced(app_env):
    c = app_env
    sid = new_session(c)
    fri, sun = plain_weekend(today_ist())
    wk = f"{fri:%-d %b} to {sun:%-d %b}"
    c.backend.understand.extend(
        [
            U("search", [("set", "guests.adults", "2")], [("range", wk)]),
            U("ask_detail"),
        ]
    )
    c.backend.vision.append(
        {"ocr_text": "Casa Azul Villas", "tags": ["villa"], "is_property_photo": True}
    )
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        turn(ws, f"2 adults, {wk}", "t1")
        got = photo_turn(ws, upload(c, sid).json()["image_id"], "t2", text="Is this place free?")
        msg = by_type(got, "assistant_message")[0]
        assert msg["cards"] and all(x["match"] == "exact" for x in msg["cards"])
        assert all(x["title"].startswith("Casa Azul Villas · ") for x in msg["cards"])
        assert all(x["total_paise"] for x in msg["cards"])
