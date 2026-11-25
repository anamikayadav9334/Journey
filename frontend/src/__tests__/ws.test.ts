import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatSocket, type ConnectionStatus } from "../api/ws";
import type { ServerMsg } from "../api/types";

class FakeWs {
  static all: FakeWs[] = [];
  readyState = 0;
  sent: string[] = [];
  onopen: ((ev: unknown) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  constructor(public url: string) {
    FakeWs.all.push(this);
  }
  send(d: string) {
    this.sent.push(d);
  }
  close(code = 1000) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  receive(msg: ServerMsg) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  drop(code = 1006) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  get messages() {
    return this.sent.map((s) => JSON.parse(s));
  }
}

function make() {
  const statuses: ConnectionStatus[] = [];
  const received: ServerMsg[] = [];
  const h = {
    onMessage: (m: ServerMsg) => received.push(m),
    onStatus: (s: ConnectionStatus) => statuses.push(s),
    onReconnect: vi.fn(),
    onFatal: vi.fn(),
  };
  let n = 0;
  const sock = new ChatSocket("ws://x/ws/chat/s1", h, {
    makeSocket: (u) => new FakeWs(u),
    backoffMs: [100, 200],
    pingEveryMs: 1000,
    newId: () => `id-${++n}`,
  });
  return { sock, h, statuses, received };
}

describe("ChatSocket", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeWs.all = [];
  });
  afterEach(() => vi.useRealTimers());

  it("sends once open and clears on ack", () => {
    const { sock, statuses } = make();
    sock.connect();
    const id = sock.sendText("hi"); // queued while connecting
    expect(FakeWs.all[0].sent).toHaveLength(0);
    FakeWs.all[0].open();
    expect(FakeWs.all[0].messages).toEqual([{ type: "guest_message", client_msg_id: id, text: "hi" }]);
    expect(sock.pending).toBe(1);
    FakeWs.all[0].receive({ type: "ack", client_msg_id: id });
    expect(sock.pending).toBe(0);
    expect(statuses).toEqual(["connecting", "open"]);
  });

  it("reconnects with backoff, resyncs, and resends unacked messages exactly once", () => {
    const { sock, h, statuses } = make();
    sock.connect();
    FakeWs.all[0].open();
    const id = sock.sendText("book it");
    FakeWs.all[0].drop();
    expect(statuses.at(-1)).toBe("reconnecting");
    vi.advanceTimersByTime(99);
    expect(FakeWs.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeWs.all).toHaveLength(2);
    FakeWs.all[1].open();
    expect(h.onReconnect).toHaveBeenCalledTimes(1);
    expect(FakeWs.all[1].messages).toEqual([{ type: "guest_message", client_msg_id: id, text: "book it" }]);
  });

  it("backs off longer after repeated failures, capped", () => {
    const { sock } = make();
    sock.connect();
    FakeWs.all[0].drop();
    vi.advanceTimersByTime(100);
    FakeWs.all[1].drop();
    vi.advanceTimersByTime(199);
    expect(FakeWs.all).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeWs.all).toHaveLength(3);
  });

  it("stops on a fatal close (session gone)", () => {
    const { sock, h } = make();
    sock.connect();
    FakeWs.all[0].drop(4404);
    vi.advanceTimersByTime(10_000);
    expect(FakeWs.all).toHaveLength(1);
    expect(h.onFatal).toHaveBeenCalledWith("NOT_FOUND", expect.any(String));
  });

  it("pings while open and stops on close()", () => {
    const { sock } = make();
    sock.connect();
    FakeWs.all[0].open();
    vi.advanceTimersByTime(2000);
    expect(FakeWs.all[0].messages.filter((m) => m.type === "ping")).toHaveLength(2);
    sock.close();
    vi.advanceTimersByTime(5000);
    expect(FakeWs.all).toHaveLength(1);
  });

  it("actions carry payload and an id", () => {
    const { sock } = make();
    sock.connect();
    FakeWs.all[0].open();
    sock.sendAction("hold", { quote_id: "q1" });
    expect(FakeWs.all[0].messages[0]).toEqual({ type: "action", client_msg_id: "id-1", action: "hold", payload: { quote_id: "q1" } });
  });
});
