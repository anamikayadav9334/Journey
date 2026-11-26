"""Phase 9: sponsored panel + upsell through the real app (seeded ads, scripted LLM)."""

from app.core.dates import today_ist
from tests.fakes import U
from tests.integration.test_api import app_env, by_type, new_session, turn  # noqa: F401
from tests.support import plain_weekend


def quote_turn(c, ws):
    fri, sun = plain_weekend(today_ist())
    wk = f"{fri:%-d %b} to {sun:%-d %b}"
    c.backend.understand.append(
        U(
            "search",
            [("set", "destination.region", "North Goa"), ("set", "guests.adults", "3")],
            [("range", wk)],
        )
    )
    return turn(ws, f"villa in north goa {wk} for 3", "q1")


def test_ads_after_a_quote_logged_and_clickable(app_env):  # noqa: F811
    c = app_env
    sid = new_session(c)
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        rec = quote_turn(c, ws)
        ads = by_type(rec, "ads")[0]["ads"]
        reply = by_type(rec, "assistant_message")[0]["text"]
        sponsored = [a for a in ads if a["sponsored"]]
        assert sponsored and len(sponsored) <= 3
        assert all(a["reason"] == "because you're in North Goa" for a in sponsored)
        # never an ad for a property we already recommended; never in the reply text
        card_links = {
            x["link"].split("?")[0] for x in by_type(rec, "assistant_message")[0]["cards"]
        }
        for a in sponsored:
            assert a["title"] not in reply
            if a["kind"] == "property":
                assert a["link"] not in card_links
        ups = [a for a in ads if a["kind"] == "upsell"]
        if by_type(rec, "state")[0]["state"]["stage"] == "quote":
            assert ups and ups[0]["action"]["action"] == "add_addon"

    ev = c.get(f"/api/admin/events?session_id={sid}&type=ad_shown").json()["events"]
    assert {e["data"]["slug"] for e in ev} == {a["slug"] for a in sponsored}
    assert all(e["data"]["rule_id"] for e in ev)

    ad_id = sponsored[0]["id"]
    assert c.post(f"/api/sessions/{sid}/ads/{ad_id}/click").status_code == 204
    clicks = c.get(f"/api/admin/events?session_id={sid}&type=ad_clicked").json()["events"]
    assert clicks[0]["data"]["rule_id"] == sponsored[0]["slug"]
    assert c.post(f"/api/sessions/{sid}/ads/99999/click").status_code == 404


def test_add_to_trip_from_upsell_reprices_without_llm(app_env):  # noqa: F811
    c = app_env
    sid = new_session(c)
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        rec = quote_turn(c, ws)
        state = by_type(rec, "state")[0]["state"]
        if state["stage"] != "quote":  # make sure a quote exists: pick the first option
            opt = state["last_presented_options"][0]
            ws.send_json(
                {
                    "type": "action",
                    "client_msg_id": "s1",
                    "action": "select_option",
                    "payload": {"room_type_id": opt["room_type_id"]},
                }
            )
            rec = []
            while not rec or rec[-1]["type"] not in ("ads", "error"):
                rec.append(ws.receive_json())
            state = by_type(rec, "state")[0]["state"]
        before = state["quote"]["total_paise"]
        up = next(a for a in by_type(rec, "ads")[0]["ads"] if a["kind"] == "upsell")
        ws.send_json({"type": "action", "client_msg_id": "u1", **up["action"]})
        got = []
        while not got or got[-1]["type"] not in ("ads", "error"):
            got.append(ws.receive_json())
        new = by_type(got, "state")[0]["state"]
        assert up["slug"] in new["addons"]
        assert new["quote"]["total_paise"] > before
        # the add-on just chosen is no longer offered
        assert up["slug"] not in {a["slug"] for a in by_type(got, "ads")[0]["ads"]}
    assert c.backend.understand == []  # no LLM call was needed


def test_voice_flag_is_logged(app_env):  # noqa: F811
    c = app_env
    sid = new_session(c)
    c.backend.understand.append(U("greeting"))
    with c.websocket_connect(f"/ws/chat/{sid}") as ws:
        ws.send_json({"type": "guest_message", "client_msg_id": "v1", "text": "hi", "voice": True})
        while ws.receive_json()["type"] != "ads":
            pass
    ev = c.get(f"/api/admin/events?session_id={sid}&type=guest_message").json()["events"]
    assert ev[0]["data"]["voice"] is True
