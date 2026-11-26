// Guest chat socket: auto-reconnect with backoff, keep-alive pings, and exactly-once
// sends (every message carries a client_msg_id; unacknowledged ones are resent after a
// reconnect and the server ignores duplicates).

import type { ClientMsg, ServerMsg } from "./types";

export type ConnectionStatus = "connecting" | "open" | "reconnecting" | "closed";

export interface SocketHandlers {
  onMessage: (msg: ServerMsg) => void;
  onStatus: (status: ConnectionStatus) => void;
  /** Called after a *re*connect: the app should re-fetch the transcript + state. */
  onReconnect: () => void;
  /** The server closed for good (session gone / demo full): don't retry. */
  onFatal: (code: string, message: string) => void;
}

interface WsLike {
  readyState: number;
  send(data: string): void;
  close(code?: number): void;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: { code: number }) => void) | null;
  onmessage: ((ev: { data: string }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
}

export interface SocketOptions {
  makeSocket?: (url: string) => WsLike;
  backoffMs?: number[];
  pingEveryMs?: number;
  newId?: () => string;
}

const OPEN = 1;
const FATAL_CLOSE = new Set([4404, 4429, 4500]);
const DEFAULT_BACKOFF = [500, 1000, 2000, 4000, 8000];

export function newClientMsgId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `m-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export class ChatSocket {
  private ws: WsLike | null = null;
  private attempt = 0;
  private everOpened = false;
  private stopped = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  /** Sent (or queued) but not yet acknowledged, in order. */
  private unacked = new Map<string, ClientMsg>();
  private readonly opts: Required<SocketOptions>;

  constructor(
    private url: string,
    private handlers: SocketHandlers,
    opts: SocketOptions = {},
  ) {
    this.opts = {
      makeSocket: opts.makeSocket ?? ((u) => new WebSocket(u) as unknown as WsLike),
      backoffMs: opts.backoffMs ?? DEFAULT_BACKOFF,
      pingEveryMs: opts.pingEveryMs ?? 25_000,
      newId: opts.newId ?? newClientMsgId,
    };
  }

  connect(): void {
    this.stopped = false;
    this.handlers.onStatus(this.everOpened ? "reconnecting" : "connecting");
    const ws = this.opts.makeSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      const wasReconnect = this.everOpened;
      this.everOpened = true;
      this.attempt = 0;
      this.handlers.onStatus("open");
      this.startPing();
      if (wasReconnect) this.handlers.onReconnect();
      for (const msg of this.unacked.values()) this.raw(msg); // server dedupes
    };
    ws.onmessage = (ev) => {
      let msg: ServerMsg;
      try {
        msg = JSON.parse(ev.data) as ServerMsg;
      } catch {
        return;
      }
      if (msg.type === "ack") this.unacked.delete(msg.client_msg_id);
      if (msg.type === "error" && msg.client_msg_id) this.unacked.delete(msg.client_msg_id);
      this.handlers.onMessage(msg);
    };
    ws.onerror = () => {
      /* onclose follows */
    };
    ws.onclose = (ev) => {
      this.stopPing();
      this.ws = null;
      if (this.stopped) {
        this.handlers.onStatus("closed");
        return;
      }
      if (FATAL_CLOSE.has(ev.code)) {
        this.stopped = true;
        this.handlers.onStatus("closed");
        this.handlers.onFatal(ev.code === 4404 ? "NOT_FOUND" : "DEMO_FULL", "This chat can't continue.");
        return;
      }
      this.handlers.onStatus("reconnecting");
      const wait = this.opts.backoffMs[Math.min(this.attempt, this.opts.backoffMs.length - 1)];
      this.attempt += 1;
      this.retryTimer = setTimeout(() => this.connect(), wait);
    };
  }

  close(): void {
    this.stopped = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.stopPing();
    this.ws?.close(1000);
  }

  /** Send a guest message; returns its client_msg_id. Queued while offline. */
  sendText(text: string, extra: { image_id?: string; voice?: boolean } = {}): string {
    const id = this.opts.newId();
    const msg: ClientMsg & { client_msg_id: string } = { type: "guest_message", client_msg_id: id, text };
    if (extra.image_id) msg.image_id = extra.image_id;
    if (extra.voice) msg.voice = true;
    this.enqueue(msg);
    return id;
  }

  sendAction(action: string, payload: Record<string, unknown> = {}): string {
    const id = this.opts.newId();
    this.enqueue({ type: "action", client_msg_id: id, action, payload });
    return id;
  }

  get pending(): number {
    return this.unacked.size;
  }

  private enqueue(msg: ClientMsg & { client_msg_id: string }): void {
    this.unacked.set(msg.client_msg_id, msg);
    this.raw(msg);
  }

  private raw(msg: ClientMsg): void {
    if (this.ws && this.ws.readyState === OPEN) this.ws.send(JSON.stringify(msg));
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = setInterval(() => this.raw({ type: "ping" }), this.opts.pingEveryMs);
  }

  private stopPing(): void {
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.pingTimer = null;
  }
}
