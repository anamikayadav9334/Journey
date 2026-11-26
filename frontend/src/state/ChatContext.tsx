// Owns the guest's chat session: bootstrap (resume or create), the socket, and actions.

import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef } from "react";
import type { ReactNode } from "react";
import { api, ApiError, wsUrl } from "../api/client";
import { ChatSocket } from "../api/ws";
import { chatReducer, initialChat, type ChatState } from "./chatReducer";

const SESSION_KEY = "journey_session";

function readSessionId(): string | null {
  try {
    return localStorage.getItem(SESSION_KEY);
  } catch {
    return null;
  }
}

function writeSessionId(id: string | null): void {
  try {
    if (id) localStorage.setItem(SESSION_KEY, id);
    else localStorage.removeItem(SESSION_KEY);
  } catch {
    /* private mode: the chat just won't survive a reload */
  }
}

interface ChatApi {
  state: ChatState;
  sendText: (text: string, opts?: { voice?: boolean }) => void;
  sendAction: (action: string, payload?: Record<string, unknown>) => void;
  sendPhoto: (file: File, text: string) => Promise<void>;
  newChat: () => void;
  clearChanges: () => void;
}

const Ctx = createContext<ChatApi | null>(null);

export function ChatProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(chatReducer, initialChat);
  const socketRef = useRef<ChatSocket | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function resync(id: string) {
      const view = await api.getSession(id);
      if (!cancelled) dispatch({ type: "loaded", sessionId: id, messages: view.messages, trip: view.state, staff: view.staff_name });
    }

    async function boot() {
      let id = readSessionId();
      try {
        if (id) {
          try {
            await resync(id);
          } catch (e) {
            if (e instanceof ApiError && e.code === "NOT_FOUND") id = null;
            else throw e;
          }
        }
        if (!id) {
          const created = await api.createSession();
          id = created.session_id;
          writeSessionId(id);
          await resync(id);
        }
      } catch (e) {
        if (cancelled) return;
        if (e instanceof ApiError && (e.code === "DEMO_FULL" || e.code === "RATE_LIMITED")) {
          dispatch({ type: "full", message: e.message });
        } else {
          dispatch({ type: "fatal", message: e instanceof Error ? e.message : "Something went wrong." });
        }
        return;
      }
      if (cancelled || !id) return;
      const sid = id;
      const sock = new ChatSocket(wsUrl(`/ws/chat/${sid}`), {
        onMessage: (msg) => dispatch({ type: "server", msg }),
        onStatus: (status) => dispatch({ type: "connection", status }),
        onReconnect: () => {
          resync(sid).catch(() => undefined);
        },
        onFatal: () => {
          writeSessionId(null);
          dispatch({ type: "fatal", message: "This chat has ended. Start a new one to continue." });
        },
      });
      socketRef.current = sock;
      sock.connect();
    }

    boot();
    return () => {
      cancelled = true;
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, []);

  const sendText = useCallback((text: string, opts: { voice?: boolean } = {}) => {
    const t = text.trim();
    if (!t || !socketRef.current) return;
    const id = socketRef.current.sendText(t, { voice: opts.voice });
    dispatch({ type: "guest_sent", id, text: t });
  }, []);

  const sendPhoto = useCallback(
    async (file: File, text: string) => {
      const sid = state.sessionId;
      if (!sid || !socketRef.current) return;
      const up = await api.uploadImage(sid, file); // throws ApiError with a guest-friendly message
      const t = text.trim();
      const id = socketRef.current.sendText(t, { image_id: up.image_id });
      dispatch({ type: "guest_sent", id, text: t, imageUrl: up.url });
    },
    [state.sessionId],
  );

  const sendAction = useCallback((action: string, payload: Record<string, unknown> = {}) => {
    socketRef.current?.sendAction(action, payload);
  }, []);

  const newChat = useCallback(() => {
    writeSessionId(null);
    window.location.assign("/");
  }, []);

  const clearChanges = useCallback(() => dispatch({ type: "clear_changes" }), []);

  const value = useMemo(
    () => ({ state, sendText, sendAction, sendPhoto, newChat, clearChanges }),
    [state, sendText, sendAction, sendPhoto, newChat, clearChanges],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useChat(): ChatApi {
  const v = useContext(Ctx);
  if (!v) throw new Error("useChat must be used inside <ChatProvider>");
  return v;
}
