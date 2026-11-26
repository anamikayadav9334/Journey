import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AdminMetrics, AdminSession, Handoff, StoredMessage } from "../api/types";
import Admin, { ChatPanel, duration, HandoffQueue, KpiTiles, TracePanel } from "../pages/Admin";
import { chatReducer, initialChat } from "../state/chatReducer";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

const metrics: AdminMetrics = {
  as_of: "2026-11-26T10:00:00+05:30",
  sessions_today: 4,
  active_sessions: 2,
  session_cap: 5,
  median_reply_ms: 1800,
  avg_chat_seconds: 400,
  llm: { requests: 9, tokens_used: 12500, budget: 1_000_000, budget_left: 987500, degraded: false },
  handoffs: 1,
  grounding_blocks: 2,
  errors: 0,
  funnel: { inquiry: 4, quote: 2, hold: 1, paid: 1 },
};

const handoff: Handoff = {
  handoff_id: 7,
  session_id: "abcdef12-0000-0000-0000-000000000000",
  status: "waiting",
  reason: "asked_for_human",
  summary: { destination: "Anjuna", property: "Casa Azul Villas", room: "Private Pool Villa", adults: 4, quote_total_paise: 4547200 },
  staff_name: null,
  created_at: new Date(Date.now() - 48_000).toISOString(),
  taken_at: null,
};

const session = (over: Partial<AdminSession> = {}): AdminSession => ({
  session_id: handoff.session_id,
  created_at: new Date().toISOString(),
  last_active_at: new Date().toISOString(),
  mode: "ai",
  status: "active",
  guest_name: "Demo Guest",
  guest_phone: "+91 900XXXXX01",
  messages: 3,
  stage: "quote",
  destination: "Anjuna",
  check_in: null,
  check_out: null,
  quote_total_paise: 4547200,
  handoff,
  ...over,
});

describe("formatting", () => {
  it("durations", () => {
    expect(duration(null)).toBe("—");
    expect(duration(48)).toBe("48s");
    expect(duration(400)).toBe("6m 40s");
  });
});

describe("KPI tiles", () => {
  it("shows today's numbers and flags grounding blocks", () => {
    render(<KpiTiles m={metrics} />);
    expect(screen.getByText("1.8 s")).toBeTruthy();
    expect(screen.getByText("6m 40s")).toBeTruthy();
    expect(screen.getByText("12.5k / 1000k")).toBeTruthy();
    expect(screen.getByText("2").className).toMatch(/text-danger/);
  });
});

describe("Needs human queue", () => {
  it("shows the code-built summary and needs the passcode to take over", () => {
    const onTakeover = vi.fn();
    const { rerender } = render(
      <HandoffQueue items={[handoff]} now={Date.now()} canAct={false} busy={null} onTakeover={onTakeover} onView={vi.fn()} />,
    );
    expect(screen.getByText("1 waiting")).toBeTruthy();
    expect(screen.getByText(/Guest asked for a person/)).toBeTruthy();
    expect(screen.getByText(/Casa Azul Villas · Private Pool Villa/)).toBeTruthy();
    expect(screen.getByText(/₹45,472/)).toBeTruthy();
    const btn = screen.getByRole("button", { name: "Take over chat" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    rerender(<HandoffQueue items={[handoff]} now={Date.now()} canAct busy={null} onTakeover={onTakeover} onView={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over chat" }));
    expect(onTakeover).toHaveBeenCalledWith(handoff.session_id);
  });

  it("empty queue", () => {
    render(<HandoffQueue items={[]} now={0} canAct busy={null} onTakeover={vi.fn()} onView={vi.fn()} />);
    expect(screen.getByText(/Nobody is waiting/)).toBeTruthy();
  });
});

describe("Chat panel", () => {
  const msgs: StoredMessage[] = [
    { role: "guest", text: "I want a person", turn_id: "t1", payload: {}, created_at: "" },
    { role: "system", text: "Priya from Journey joined the chat.", turn_id: null, payload: {}, created_at: "" },
    { role: "staff", text: "Hi!", turn_id: null, payload: { staff_name: "Priya from Journey" }, created_at: "" },
  ];

  it("staff can send and hand back while in control", async () => {
    const onSend = vi.fn().mockResolvedValue(true);
    const onHandback = vi.fn();
    render(
      <ChatPanel session={session({ mode: "human" })} messages={msgs} canAct busy={false} error={null}
        onTakeover={vi.fn()} onHandback={onHandback} onSend={onSend} />,
    );
    expect(screen.getByText("Staff in control")).toBeTruthy();
    expect(screen.getByText("Priya from Journey")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Message to guest"), { target: { value: "Checking now" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Checking now"));
    await waitFor(() => expect((screen.getByLabelText("Message to guest") as HTMLInputElement).value).toBe(""));
    fireEvent.click(screen.getByRole("button", { name: "Hand back to AI" }));
    expect(onHandback).toHaveBeenCalled();
  });

  it("without the passcode there are no staff controls", () => {
    render(
      <ChatPanel session={session()} messages={[]} canAct={false} busy={false} error={null}
        onTakeover={vi.fn()} onHandback={vi.fn()} onSend={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: "Take over chat" })).toBeNull();
    expect(screen.getByText(/Enter the admin passcode/)).toBeTruthy();
  });
});

describe("Trace panel", () => {
  it("shows tools and a grounding block", () => {
    render(
      <TracePanel
        turns={[
          {
            turn_id: "t1", ts: "2026-11-26T10:00:00Z", latency_ms: 1600, route: "normal", total_ms: 1600,
            plan: { next_action: "present_quote", rule: "5_quote" },
            tools: [{ tool: "calculate_price", ok: true, ms: 8, error: null }],
            merge: { changed: ["guests.adults"], ignored: [], issues: [] },
            understand: { ms: 700, result: { intent: "search" } },
            respond: { source: "template", violations: ["amount 45,000 not in facts"] },
          },
        ]}
      />,
    );
    expect(screen.getByText(/calculate_price/)).toBeTruthy();
    expect(screen.getByText("guests.adults")).toBeTruthy();
    expect(screen.getByText("Grounding blocked the draft")).toBeTruthy();
  });
});

describe("guest side keeps staff after refresh", () => {
  it("loaded with a staff name + stored staff message names", () => {
    const s = chatReducer(initialChat, {
      type: "loaded", sessionId: "s1", trip: null as never, staff: "Priya from Journey",
      messages: [{ role: "staff", text: "Hi", turn_id: null, payload: { staff_name: "Priya from Journey" }, created_at: "" }],
    });
    expect(s.staff).toBe("Priya from Journey");
    expect(s.messages[0].staffName).toBe("Priya from Journey");
    const s2 = chatReducer(s, { type: "server", msg: { type: "staff_message", text: "On it", name: "Priya from Journey" } });
    expect(s2.messages.at(-1)?.staffName).toBe("Priya from Journey");
  });
});

// ---------------------------------------------------------------- whole page

class FakeWS {
  readyState = 0;
  onopen: ((e: unknown) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: ((e: unknown) => void) | null = null;
  send() {}
  close() {}
}

describe("Admin page", () => {
  let calls: { url: string; init?: RequestInit }[];
  beforeEach(() => {
    calls = [];
    vi.stubGlobal("WebSocket", FakeWS);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        const json = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
        if (url.includes("/takeover")) {
          const ok = (init?.headers as Record<string, string>)["x-admin-passcode"] === "right";
          return ok ? json({ ...handoff, status: "active" }) : json({ error: { code: "UNAUTHORIZED", message: "no" } }, 401);
        }
        if (url.startsWith("/api/admin/metrics")) return json(metrics);
        if (url.startsWith("/api/admin/sessions/") && url.endsWith("/trace")) return json({ session_id: "x", turns: [] });
        if (url.startsWith("/api/admin/sessions")) return json({ sessions: [session()] });
        if (url.startsWith("/api/admin/handoffs")) return json({ handoffs: [handoff] });
        if (url.startsWith("/api/admin/events")) return json({ events: [] });
        if (url.startsWith("/api/sessions/")) return json({ session_id: "x", mode: "ai", status: "active", state: {}, messages: [] });
        return json({}, 404);
      }),
    );
  });

  it("loads, unlocks with the passcode, and a wrong passcode is forgotten", async () => {
    render(<Admin />);
    const queue = await screen.findByRole("region", { name: "Needs human" });
    await within(queue).findByText(/Casa Azul Villas/);
    fireEvent.change(screen.getByLabelText("Admin passcode"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock staff actions" }));
    expect(screen.getByText("Staff actions unlocked")).toBeTruthy();
    fireEvent.click(within(queue).getByRole("button", { name: "Take over chat" }));
    await screen.findByText("Wrong passcode. Please enter it again.");
    expect(screen.getByLabelText("Admin passcode")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Admin passcode"), { target: { value: "right" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock staff actions" }));
    fireEvent.click(within(queue).getByRole("button", { name: "Take over chat" }));
    await waitFor(() => {
      const ok = calls.filter((c) => c.url.includes("/takeover"));
      expect(ok).toHaveLength(2);
      expect((ok[1].init?.headers as Record<string, string>)["x-admin-passcode"]).toBe("right");
    });
  });
});
