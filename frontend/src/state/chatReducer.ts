// Pure chat state: transcript, trip state, typing/queued indicators, connection.

import type { Ad, Card, ServerMsg, StoredMessage, TripState } from "../api/types";
import type { ConnectionStatus } from "../api/ws";
import { tripChanges, type TripField } from "../lib/tripDiff";

export interface ChatMessage {
  id: string;
  role: "guest" | "assistant" | "staff" | "system";
  text: string;
  cards: Card[];
  chips: string[];
  tools: string[];
  pending?: boolean; // guest message not yet acknowledged
  failed?: string; // error shown under a guest message
  staffName?: string;
  imageUrl?: string; // photo the guest sent
}

export interface ChatState {
  phase: "loading" | "ready" | "full" | "error";
  sessionId: string | null;
  connection: ConnectionStatus;
  messages: ChatMessage[];
  trip: TripState | null;
  changes: Partial<Record<TripField, string>>;
  typing: boolean;
  queuedEta: number | null;
  ads: Ad[];
  staff: string | null;
  error: string | null;
}

export const initialChat: ChatState = {
  phase: "loading",
  sessionId: null,
  connection: "connecting",
  messages: [],
  trip: null,
  changes: {},
  typing: false,
  queuedEta: null,
  ads: [],
  staff: null,
  error: null,
};

export type ChatAction =
  | { type: "loaded"; sessionId: string; messages: StoredMessage[]; trip: TripState; staff?: string | null }
  | { type: "full"; message: string }
  | { type: "fatal"; message: string }
  | { type: "connection"; status: ConnectionStatus }
  | { type: "guest_sent"; id: string; text: string; imageUrl?: string }
  | { type: "server"; msg: ServerMsg }
  | { type: "clear_changes" };

export function fromStored(m: StoredMessage, i: number): ChatMessage {
  return {
    id: `${m.turn_id ?? "x"}-${m.role}-${i}`,
    role: m.role,
    text: m.text,
    cards: m.payload?.cards ?? [],
    chips: m.payload?.chips ?? [],
    tools: m.payload?.tools ?? [],
    imageUrl: m.payload?.image_url,
    staffName: m.payload?.staff_name,
  };
}

export function chatReducer(s: ChatState, a: ChatAction): ChatState {
  switch (a.type) {
    case "loaded":
      // Fresh load or resync after reconnect: server transcript wins; keep unsent messages.
      return {
        ...s,
        phase: "ready",
        sessionId: a.sessionId,
        messages: [...a.messages.map(fromStored), ...s.messages.filter((m) => m.pending)],
        trip: a.trip,
        staff: a.staff ?? null,
        error: null,
      };
    case "full":
      return { ...s, phase: "full", error: a.message };
    case "fatal":
      return { ...s, phase: "error", error: a.message };
    case "connection":
      return { ...s, connection: a.status };
    case "guest_sent":
      return {
        ...s,
        messages: [
          ...s.messages,
          { id: a.id, role: "guest", text: a.text, cards: [], chips: [], tools: [], pending: true, imageUrl: a.imageUrl },
        ],
      };
    case "clear_changes":
      return { ...s, changes: {} };
    case "server":
      return onServer(s, a.msg);
  }
}

function onServer(s: ChatState, msg: ServerMsg): ChatState {
  switch (msg.type) {
    case "ack":
      return {
        ...s,
        messages: s.messages.map((m) => (m.id === msg.client_msg_id ? { ...m, pending: false } : m)),
      };
    case "typing":
      return { ...s, typing: true };
    case "queued":
      return { ...s, typing: true, queuedEta: msg.eta_s };
    case "assistant_message":
      return {
        ...s,
        typing: false,
        queuedEta: null,
        messages: [
          ...s.messages,
          {
            id: msg.turn_id ? `${msg.turn_id}-a` : `sys-${s.messages.length}`,
            role: "assistant",
            text: msg.text,
            cards: msg.cards ?? [],
            chips: msg.chips ?? [],
            tools: msg.tools ?? [],
          },
        ],
      };
    case "state":
      return { ...s, typing: false, trip: msg.state, changes: { ...s.changes, ...tripChanges(s.trip, msg.state) } };
    case "ads":
      return { ...s, ads: msg.ads };
    case "staff_joined":
      return { ...s, staff: msg.name, messages: [...s.messages, sys(s, `${msg.name} joined the chat.`)] };
    case "staff_message":
      return {
        ...s,
        typing: false,
        messages: [
          ...s.messages,
          { id: `staff-${s.messages.length}`, role: "staff", text: msg.text, cards: [], chips: [], tools: [],
            staffName: msg.name ?? s.staff ?? "Journey team" },
        ],
      };
    case "staff_left":
      return { ...s, staff: null, messages: [...s.messages, sys(s, "Journey is back to help you.")] };
    case "error":
      return {
        ...s,
        typing: false,
        queuedEta: null,
        messages: msg.client_msg_id
          ? s.messages.map((m) =>
              m.id === msg.client_msg_id ? { ...m, pending: false, failed: msg.message } : m,
            )
          : [...s.messages, sys(s, msg.message)],
      };
    case "pong":
      return s;
  }
}

function sys(s: ChatState, text: string): ChatMessage {
  return { id: `sys-${s.messages.length}`, role: "system", text, cards: [], chips: [], tools: [] };
}

/** Chips to show under the thread: the latest assistant message's, if it is the last one. */
export function currentChips(s: ChatState): string[] {
  const last = s.messages[s.messages.length - 1];
  return last && last.role === "assistant" && !s.typing ? last.chips : [];
}
