import { describe, expect, it } from "vitest";
import { chipIntent } from "../lib/chips";
import { countdown, formatRange, guestsText, inr } from "../lib/format";
import { tripChanges } from "../lib/tripDiff";
import { chatReducer, currentChips, initialChat, type ChatState } from "../state/chatReducer";
import { GOLDEN, trip } from "./fixtures";

const QUOTE = { quote_id: "q1", total_paise: 4_547_200, breakdown: GOLDEN, valid_until: "2030-01-01T00:00:00Z" };

describe("format", () => {
  it("formats rupees with Indian grouping", () => {
    expect(inr(4_547_200)).toBe("₹45,472");
    expect(inr(12_345_600)).toBe("₹1,23,456");
  });
  it("formats ranges like the backend", () => {
    expect(formatRange("2026-12-04", "2026-12-06")).toBe("Fri 4 – Sun 6 Dec");
    expect(formatRange("2026-12-28", "2027-01-02")).toBe("Mon 28 Dec – Sat 2 Jan");
  });
  it("guests text", () => {
    expect(guestsText({ adults: 2, children: 1, children_ages: [4] })).toBe("2 adults, 1 child");
    expect(guestsText({ adults: 1, children: 0, children_ages: [] })).toBe("1 adult");
    expect(guestsText({ adults: null, children: 0, children_ages: [] })).toBeNull();
  });
  it("countdown", () => {
    const now = Date.parse("2026-12-01T10:00:00Z");
    expect(countdown("2026-12-01T12:05:09Z", now)).toBe("2:05:09");
    expect(countdown("2026-12-01T09:00:00Z", now)).toBeNull();
  });
});

describe("chip intents", () => {
  it("hold chips become a structured hold action when a quote exists", () => {
    expect(chipIntent("Hold for 24 hours", trip({ quote: QUOTE }))).toEqual({
      kind: "action", action: "hold", payload: { quote_id: "q1" },
    });
    expect(chipIntent("Yes, hold it", trip({ quote: QUOTE })).kind).toBe("action");
    expect(chipIntent("Hold for 24 hours", trip())).toEqual({ kind: "text", text: "Hold for 24 hours" });
  });
  it("pay chip opens checkout for an active hold", () => {
    const t = trip({ quote: QUOTE, hold: { hold_id: "h1", status: "active", expires_at: "2030-01-01T00:00:00Z" } });
    expect(chipIntent("Pay now (demo)", t)).toEqual({ kind: "navigate", to: "/checkout/h1" });
    expect(chipIntent("Hold for 24 hours", t).kind).toBe("text"); // already held
  });
  it("add-on chips re-price without the LLM", () => {
    expect(chipIntent("Add breakfast", trip({ quote: QUOTE }))).toEqual({
      kind: "action", action: "add_addon", payload: { slug: "breakfast" },
    });
    expect(chipIntent("Add airport pickup", trip({ quote: QUOTE })).kind).toBe("action");
  });
  it("everything else is plain text", () => {
    expect(chipIntent("Any cheaper option?", trip({ quote: QUOTE }))).toEqual({ kind: "text", text: "Any cheaper option?" });
    expect(chipIntent("North Goa", null)).toEqual({ kind: "text", text: "North Goa" });
  });
});

describe("trip changes", () => {
  it("reports old values of changed fields only", () => {
    const before = trip();
    const after = trip({ guests: { adults: 4, children: 0, children_ages: [] }, check_out: "2026-12-07", nights: 3 });
    expect(tripChanges(before, after)).toEqual({ guests: "3 adults", dates: "Fri 4 – Sun 6 Dec" });
    expect(tripChanges(null, after)).toEqual({});
    expect(tripChanges(trip({ budget: { max_per_night_paise: null, flexible: false } }), after)).toEqual({
      guests: "3 adults", dates: "Fri 4 – Sun 6 Dec",
    }); // empty -> value is not an "update"
  });
});

describe("chat reducer", () => {
  const ready: ChatState = { ...initialChat, phase: "ready", sessionId: "s1", trip: trip() };

  it("guest message is pending until acked", () => {
    let s = chatReducer(ready, { type: "guest_sent", id: "c1", text: "hi" });
    expect(s.messages[0]).toMatchObject({ role: "guest", pending: true });
    s = chatReducer(s, { type: "server", msg: { type: "ack", client_msg_id: "c1" } });
    expect(s.messages[0].pending).toBe(false);
  });

  it("typing -> queued -> reply clears indicators and exposes chips", () => {
    let s = chatReducer(ready, { type: "server", msg: { type: "typing" } });
    s = chatReducer(s, { type: "server", msg: { type: "queued", eta_s: 3 } });
    expect(s.typing && s.queuedEta === 3).toBe(true);
    expect(currentChips(s)).toEqual([]);
    s = chatReducer(s, {
      type: "server",
      msg: { type: "assistant_message", turn_id: "t1", text: "Here you go", cards: [], chips: ["Hold for 24 hours"], tools: ["calculate_price"] },
    });
    expect(s.typing).toBe(false);
    expect(s.queuedEta).toBeNull();
    expect(s.messages.at(-1)?.tools).toEqual(["calculate_price"]);
    expect(currentChips(s)).toEqual(["Hold for 24 hours"]);
  });

  it("state updates record 'updated from' changes", () => {
    const next = trip({ guests: { adults: 4, children: 0, children_ages: [] } });
    const s = chatReducer(ready, { type: "server", msg: { type: "state", state: next } });
    expect(s.trip?.guests.adults).toBe(4);
    expect(s.changes).toEqual({ guests: "3 adults" });
    expect(chatReducer(s, { type: "clear_changes" }).changes).toEqual({});
  });

  it("errors attach to the failed message", () => {
    let s = chatReducer(ready, { type: "guest_sent", id: "c9", text: "x" });
    s = chatReducer(s, { type: "server", msg: { type: "error", code: "VALIDATION", message: "Too long", client_msg_id: "c9" } });
    expect(s.messages[0]).toMatchObject({ pending: false, failed: "Too long" });
  });

  it("resync keeps unsent messages after the server transcript", () => {
    let s = chatReducer(ready, { type: "guest_sent", id: "c1", text: "offline msg" });
    s = chatReducer(s, {
      type: "loaded", sessionId: "s1", trip: trip(),
      messages: [{ role: "guest", text: "hello", turn_id: "t0", payload: null, created_at: "" },
                 { role: "assistant", text: "Hi!", turn_id: "t0", payload: { chips: ["North Goa"] }, created_at: "" }],
    });
    expect(s.messages.map((m) => m.text)).toEqual(["hello", "Hi!", "offline msg"]);
  });

  it("staff takeover messages (Phase 8 protocol)", () => {
    let s = chatReducer(ready, { type: "server", msg: { type: "staff_joined", name: "Priya" } });
    s = chatReducer(s, { type: "server", msg: { type: "staff_message", text: "Hi, Priya here" } });
    expect(s.messages.at(-1)).toMatchObject({ role: "staff", staffName: "Priya" });
  });
});
