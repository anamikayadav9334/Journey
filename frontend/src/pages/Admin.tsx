// Admin dashboard (section 1.3, 17, 21): KPIs, "Needs human" queue with takeover, live
// sessions, funnel, per-turn trace and audit log. Reads are open; staff actions need the
// passcode (kept only for this browser tab).
import { useCallback, useEffect, useRef, useState } from "react";
import { admin, api, ApiError, wsUrl } from "../api/client";
import type {
  AdminEvent,
  AdminMetrics,
  AdminServerMsg,
  AdminSession,
  Handoff,
  StoredMessage,
  TraceTurn,
} from "../api/types";
import { ChatSocket } from "../api/ws";
import { formatRange, humanize, inr } from "../lib/format";

const PASS_KEY = "journey.admin.passcode";

function loadPass(): string {
  try {
    return sessionStorage.getItem(PASS_KEY) ?? "";
  } catch {
    return "";
  }
}

function savePass(v: string): void {
  try {
    if (v) sessionStorage.setItem(PASS_KEY, v);
    else sessionStorage.removeItem(PASS_KEY);
  } catch {
    /* private mode: keep it in memory only */
  }
}

export function shortId(id: string): string {
  return `#${id.slice(0, 6)}`;
}

export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

export function compact(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1)}k` : String(n);
}

const REASON: Record<string, string> = {
  asked_for_human: "Guest asked for a person",
  frustrated_twice: "Guest frustrated twice",
  money_complaint: "Refund / payment complaint",
  staff_initiated: "Staff joined",
};

// ---------------------------------------------------------------- pieces

export function KpiTiles({ m }: { m: AdminMetrics | null }) {
  const tiles: [string, string, boolean?][] = m
    ? [
        ["Sessions today", String(m.sessions_today)],
        ["Live now", `${m.active_sessions} / ${m.session_cap}`],
        ["Median reply time", m.median_reply_ms == null ? "—" : `${(m.median_reply_ms / 1000).toFixed(1)} s`],
        ["Tokens used", `${compact(m.llm.tokens_used)} / ${compact(m.llm.budget)}`],
        ["Avg time on chat", duration(m.avg_chat_seconds)],
        ["Handoffs to human", String(m.handoffs)],
        ["Replies blocked by grounding", String(m.grounding_blocks), m.grounding_blocks > 0],
        ["Errors", String(m.errors), m.errors > 0],
      ]
    : [];
  return (
    <section aria-label="Today at a glance" className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
      {m == null && <p className="col-span-full m-0 text-sm text-muted">Loading metrics…</p>}
      {tiles.map(([label, value, bad]) => (
        <div key={label} className="panel px-4 py-3.5">
          <div className="text-xs font-semibold text-muted">{label}</div>
          <div className={`mt-1.5 font-heading text-2xl font-bold ${bad ? "text-danger" : ""}`}>{value}</div>
        </div>
      ))}
      {m?.llm.degraded && (
        <p role="status" className="col-span-full m-0 rounded-xl bg-sponsored-bg px-3 py-2 text-sm text-sponsored">
          AI is in limited mode (budget or provider issue). Guests get simple guided replies.
        </p>
      )}
    </section>
  );
}

export function Funnel({ f }: { f: AdminMetrics["funnel"] | undefined }) {
  const rows: [string, number][] = f
    ? [
        ["Inquiry", f.inquiry],
        ["Quote", f.quote],
        ["Hold", f.hold],
        ["Paid (demo)", f.paid],
      ]
    : [];
  const top = Math.max(1, f?.inquiry ?? 1);
  return (
    <section className="panel p-[18px]">
      <h2 className="m-0 mb-3.5 text-[19px]">Booking funnel · today</h2>
      <div className="flex flex-col gap-2.5 text-[13px]">
        {rows.map(([label, n]) => (
          <div key={label}>
            <div className="flex justify-between">
              <span>{label}</span>
              <span className="font-bold">{n}</span>
            </div>
            <div className="mt-1 h-2.5 rounded bg-bubble">
              <div className="h-2.5 rounded bg-accent" style={{ width: `${Math.round((n / top) * 100)}%` }} />
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function tripLine(s: Handoff["summary"]): string {
  const bits = [
    s.destination,
    s.property && s.room ? `${s.property} · ${s.room}` : s.property,
    s.check_in && s.check_out ? formatRange(s.check_in, s.check_out) : null,
    s.adults ? `${s.adults} adult${s.adults > 1 ? "s" : ""}${s.children ? ` + ${s.children} kids` : ""}` : null,
    s.quote_total_paise != null ? `quote ${inr(s.quote_total_paise)}` : null,
  ].filter(Boolean);
  return bits.length ? bits.join(" · ") : "No trip details yet";
}

export function HandoffQueue({
  items,
  now,
  canAct,
  busy,
  onTakeover,
  onView,
}: {
  items: Handoff[];
  now: number;
  canAct: boolean;
  busy: string | null;
  onTakeover: (sid: string) => void;
  onView: (sid: string) => void;
}) {
  const waiting = items.filter((h) => h.status === "waiting").length;
  return (
    <section
      aria-label="Needs human"
      className={`flex flex-col gap-3 rounded-2xl border bg-white p-[18px] ${waiting ? "border-[#E8B4AE]" : "border-line"}`}
    >
      <div className="flex items-center justify-between">
        <h2 className="m-0 text-[19px]">Needs human</h2>
        <span className={`pill ${waiting ? "bg-danger-bg text-danger" : "bg-bubble text-muted"}`}>
          {waiting} waiting
        </span>
      </div>
      {items.length === 0 && <p className="m-0 text-sm text-muted">Nobody is waiting. The AI is handling every chat.</p>}
      {items.map((h) => {
        const since = h.created_at ? (now - Date.parse(h.created_at)) / 1000 : null;
        return (
          <div key={h.handoff_id} className="flex flex-col gap-2 border-t border-line pt-3 first-of-type:border-0 first-of-type:pt-0">
            <div className="text-sm leading-relaxed">
              <div className="font-bold">
                <span className="font-mono">{shortId(h.session_id)}</span> · Demo Guest
              </div>
              <div className="text-muted">Reason: {REASON[h.reason] ?? humanize(h.reason)}</div>
              <div className="text-muted">{tripLine(h.summary)}</div>
              <div className="text-muted">
                {h.status === "waiting" ? `Waiting ${duration(since)}` : `${h.staff_name} is in the chat`}
              </div>
            </div>
            <div className="flex gap-2.5">
              {h.status === "waiting" && (
                <button
                  type="button"
                  className="btn-primary flex-1"
                  disabled={!canAct || busy === h.session_id}
                  title={canAct ? undefined : "Enter the admin passcode first"}
                  onClick={() => onTakeover(h.session_id)}
                >
                  Take over chat
                </button>
              )}
              <button type="button" className="btn-secondary" onClick={() => onView(h.session_id)}>
                View
              </button>
            </div>
          </div>
        );
      })}
    </section>
  );
}

function stageLabel(s: AdminSession): { text: string; tone: string } {
  if (s.handoff?.status === "waiting") return { text: "Needs human", tone: "text-danger" };
  if (s.mode === "human") return { text: "Staff chatting", tone: "text-sponsored" };
  if (s.status === "closed") return { text: "Closed", tone: "text-muted" };
  return { text: humanize(s.stage), tone: s.stage === "paid" ? "text-accent-dark" : "" };
}

export function SessionsTable({
  rows,
  selected,
  now,
  onSelect,
}: {
  rows: AdminSession[];
  selected: string | null;
  now: number;
  onSelect: (sid: string) => void;
}) {
  return (
    <section className="panel min-w-0 flex-[999_1_640px] p-[18px]">
      <h2 className="m-0 mb-3 text-[19px]">Live sessions</h2>
      {rows.length === 0 ? (
        <p className="m-0 text-sm text-muted">No chats yet today.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-[13px]">
            <thead>
              <tr className="text-left text-xs text-muted">
                <th className="py-2 pr-2 font-semibold">Session</th>
                <th className="p-2 font-semibold">Trip</th>
                <th className="p-2 font-semibold">Stage</th>
                <th className="p-2 font-semibold">Messages</th>
                <th className="p-2 font-semibold">Last active</th>
                <th className="py-2 pl-2 font-semibold">Quote</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => {
                const st = stageLabel(s);
                const active = s.session_id === selected;
                const trip = [
                  s.destination,
                  s.check_in && s.check_out ? formatRange(s.check_in, s.check_out) : null,
                ]
                  .filter(Boolean)
                  .join(" · ");
                return (
                  <tr key={s.session_id} className={`border-t border-line ${active ? "bg-accent-soft" : ""}`}>
                    <td className="py-2.5 pr-2">
                      <button
                        type="button"
                        className="min-h-tap font-mono font-medium text-accent underline-offset-2 hover:underline"
                        aria-pressed={active}
                        onClick={() => onSelect(s.session_id)}
                      >
                        {shortId(s.session_id)}
                      </button>
                    </td>
                    <td className="p-2">{trip || "—"}</td>
                    <td className={`p-2 font-bold ${st.tone}`}>{st.text}</td>
                    <td className="p-2">{s.messages}</td>
                    <td className="p-2">{duration((now - Date.parse(s.last_active_at)) / 1000)} ago</td>
                    <td className="py-2 pl-2">{s.quote_total_paise != null ? inr(s.quote_total_paise) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function ChatPanel({
  session,
  messages,
  canAct,
  busy,
  error,
  onTakeover,
  onHandback,
  onSend,
}: {
  session: AdminSession;
  messages: StoredMessage[];
  canAct: boolean;
  busy: boolean;
  error: string | null;
  onTakeover: () => void;
  onHandback: () => void;
  onSend: (text: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  const human = session.mode === "human";
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => endRef.current?.scrollIntoView?.({ block: "nearest" }), [messages.length]);
  return (
    <section aria-label="Conversation" className="panel flex min-w-0 flex-[1_1_380px] flex-col gap-3 p-[18px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="m-0 text-[19px]">
          Chat <span className="font-mono text-base">{shortId(session.session_id)}</span>
        </h2>
        <span className={`pill ${human ? "bg-sponsored-bg text-sponsored" : "bg-accent-soft text-accent-dark"}`}>
          {human ? "Staff in control" : "AI in control"}
        </span>
      </div>
      <div className="flex max-h-[360px] flex-col gap-2 overflow-y-auto rounded-xl bg-ground p-3 text-sm">
        {messages.length === 0 && <p className="m-0 text-muted">No messages yet.</p>}
        {messages.map((m, i) =>
          m.role === "system" ? (
            <p key={i} className="m-0 self-center text-xs font-semibold text-muted">
              {m.text}
            </p>
          ) : (
            <div
              key={i}
              className={`max-w-[85%] whitespace-pre-wrap rounded-xl px-3 py-2 ${
                m.role === "guest"
                  ? "self-end bg-accent text-white"
                  : m.role === "staff"
                    ? "self-start border border-accent bg-accent-soft"
                    : "self-start bg-white"
              }`}
            >
              <div className={`text-[11px] font-bold ${m.role === "guest" ? "text-white/80" : "text-muted"}`}>
                {m.role === "guest" ? "Guest" : m.role === "staff" ? (m.payload?.staff_name ?? "Staff") : "Journey AI"}
              </div>
              {m.payload?.image_url && <div className="text-xs italic">[sent a photo]</div>}
              {m.text}
            </div>
          ),
        )}
        <div ref={endRef} />
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm font-semibold text-danger">
          {error}
        </p>
      )}
      {!canAct ? (
        <p className="m-0 text-sm text-muted">Enter the admin passcode above to take over this chat.</p>
      ) : human ? (
        <>
          <form
            className="flex gap-2"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!text.trim()) return;
              if (await onSend(text.trim())) setText("");
            }}
          >
            <label htmlFor="staff-text" className="sr-only">
              Message to guest
            </label>
            <input
              id="staff-text"
              className="min-h-tap min-w-0 flex-1 rounded-xl border border-line-strong px-3 text-sm"
              value={text}
              maxLength={1000}
              placeholder="Write to the guest…"
              onChange={(e) => setText(e.target.value)}
            />
            <button type="submit" className="btn-primary" disabled={busy || !text.trim()}>
              Send
            </button>
          </form>
          <button type="button" className="btn-secondary self-start" disabled={busy} onClick={onHandback}>
            Hand back to AI
          </button>
        </>
      ) : (
        <button
          type="button"
          className="btn-primary self-start"
          disabled={busy || session.status !== "active"}
          onClick={onTakeover}
        >
          Take over chat
        </button>
      )}
    </section>
  );
}

export function TracePanel({ turns }: { turns: TraceTurn[] }) {
  const recent = [...turns].reverse().slice(0, 8);
  return (
    <section className="panel flex flex-col gap-3.5 p-[18px]">
      <h2 className="m-0 text-[19px]">Turn trace</h2>
      {recent.length === 0 && <p className="m-0 text-sm text-muted">No turns yet.</p>}
      {recent.map((t, i) => {
        const und = t.understand?.result as { intent?: string } | null | undefined;
        const blocked = (t.respond?.violations?.length ?? 0) > 0;
        return (
          <details key={t.turn_id} open={i === 0} className="rounded-xl border border-line p-3">
            <summary className="cursor-pointer text-sm font-semibold">
              {new Date(t.ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" })} · {t.route ?? "?"} ·{" "}
              {t.plan?.next_action ?? t.reply_source ?? "—"} · {t.total_ms ?? t.latency_ms ?? "?"} ms
            </summary>
            <div className="mt-3 grid grid-cols-1 gap-3 text-[13px] md:grid-cols-4">
              <div>
                <div className="label tracking-wide">1 · UNDERSTAND</div>
                <div className="font-mono text-xs leading-relaxed">
                  {t.understand?.skipped
                    ? `skipped (${t.understand.skipped})`
                    : t.understand?.error
                      ? `error: ${t.understand.error}`
                      : `intent: ${und?.intent ?? "—"}${t.understand?.ms != null ? ` · ${t.understand.ms} ms` : ""}`}
                </div>
              </div>
              <div>
                <div className="label tracking-wide">2 · STATE CHANGE</div>
                <div className="font-mono text-xs leading-relaxed">
                  {t.merge?.changed?.length ? t.merge.changed.join(", ") : "unchanged"}
                </div>
              </div>
              <div>
                <div className="label tracking-wide">3 · TOOL CALLS</div>
                <ul className="m-0 list-none p-0 font-mono text-xs leading-relaxed">
                  {(t.tools ?? []).length === 0 && <li>none</li>}
                  {(t.tools ?? []).map((x, j) => (
                    <li key={j} className={x.ok ? "" : "text-danger"}>
                      {x.tool} <span className="text-muted">{x.ms} ms</span>
                      {x.error ? ` · ${x.error}` : ""}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="label tracking-wide">4 · CHECK + REPLY</div>
                <div className="leading-relaxed">
                  <span className={`font-bold ${blocked ? "text-danger" : "text-accent-dark"}`}>
                    {blocked ? "Grounding blocked the draft" : "Grounding passed"}
                  </span>
                  <div className="text-muted">
                    Reply from {t.respond?.source ?? t.reply_source ?? "—"}
                    {t.plan ? ` · rule ${t.plan.rule}` : ""}
                  </div>
                  {blocked && <div className="text-xs text-danger">{t.respond?.violations?.join("; ")}</div>}
                </div>
              </div>
            </div>
          </details>
        );
      })}
    </section>
  );
}

export function AuditLog({ events, scoped }: { events: AdminEvent[]; scoped: boolean }) {
  return (
    <section className="panel p-[18px]">
      <h2 className="m-0 mb-3 text-[19px]">Audit log{scoped ? " · this chat" : ""}</h2>
      {events.length === 0 ? (
        <p className="m-0 text-sm text-muted">No events yet.</p>
      ) : (
        <div className="max-h-[360px] overflow-auto">
          <table className="w-full min-w-[560px] border-collapse text-xs">
            <thead>
              <tr className="text-left text-muted">
                <th className="py-1.5 pr-2 font-semibold">Time (IST)</th>
                <th className="p-1.5 font-semibold">Type</th>
                <th className="p-1.5 font-semibold">Actor</th>
                <th className="p-1.5 font-semibold">Session</th>
                <th className="py-1.5 pl-1.5 font-semibold">Details</th>
              </tr>
            </thead>
            <tbody className="font-mono">
              {events.map((e) => (
                <tr key={e.id} className="border-t border-line align-top">
                  <td className="py-1.5 pr-2 whitespace-nowrap">
                    {new Date(e.ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" })}
                  </td>
                  <td className="p-1.5">{e.type}</td>
                  <td className="p-1.5">{e.actor}</td>
                  <td className="p-1.5">{e.session_id ? shortId(e.session_id) : "—"}</td>
                  <td className="max-w-[420px] truncate py-1.5 pl-1.5" title={JSON.stringify(e.data)}>
                    {eventDetail(e)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function eventDetail(e: AdminEvent): string {
  const d = e.data ?? {};
  if (e.type === "tool_call") return `${d.tool} ${d.ok ? "ok" : "failed"}${e.latency_ms != null ? ` · ${e.latency_ms} ms` : ""}`;
  if (e.type === "llm_call") return `${e.model ?? ""} · ${e.tokens_in ?? 0}/${e.tokens_out ?? 0} tok`;
  if (e.type === "turn_trace") return `${d.route ?? ""} · ${e.latency_ms ?? "?"} ms`;
  const s = JSON.stringify(d);
  return s === "{}" ? "" : s;
}

function PasscodeBar({ pass, onSave }: { pass: string; onSave: (v: string) => void }) {
  const [draft, setDraft] = useState("");
  if (pass) {
    return (
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="tag">Staff actions unlocked</span>
        <button type="button" className="btn-secondary" onClick={() => onSave("")}>
          Lock
        </button>
      </div>
    );
  }
  return (
    <form
      className="flex flex-wrap items-center gap-2 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        if (draft.trim()) onSave(draft.trim());
        setDraft("");
      }}
    >
      <label htmlFor="admin-pass" className="font-semibold">
        Admin passcode
      </label>
      <input
        id="admin-pass"
        type="password"
        autoComplete="off"
        className="min-h-tap w-44 rounded-xl border border-line-strong px-3"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
      />
      <button type="submit" className="btn-primary">
        Unlock staff actions
      </button>
    </form>
  );
}

// ---------------------------------------------------------------- page

export default function Admin() {
  const [metrics, setMetrics] = useState<AdminMetrics | null>(null);
  const [sessions, setSessions] = useState<AdminSession[]>([]);
  const [handoffs, setHandoffs] = useState<Handoff[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [messages, setMessages] = useState<StoredMessage[]>([]);
  const [turns, setTurns] = useState<TraceTurn[]>([]);
  const [events, setEvents] = useState<AdminEvent[]>([]);
  const [pass, setPass] = useState(loadPass);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [live, setLive] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const selectedRef = useRef<string | null>(null);
  selectedRef.current = selected;

  const refreshLists = useCallback(async () => {
    try {
      const [m, s, h] = await Promise.all([admin.metrics(), admin.sessions(), admin.handoffs()]);
      setMetrics(m);
      setSessions(s.sessions);
      setHandoffs(h.handoffs);
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof ApiError ? e.message : "Couldn't load the dashboard.");
    }
  }, []);

  const refreshDetail = useCallback(async (sid: string | null) => {
    try {
      const [ev, tr, view] = await Promise.all([
        admin.events({ session_id: sid ?? undefined, limit: 60 }),
        sid ? admin.trace(sid) : Promise.resolve({ turns: [] as TraceTurn[] }),
        sid ? api.getSession(sid) : Promise.resolve(null),
      ]);
      if (selectedRef.current !== sid) return; // user moved on
      setEvents(ev.events);
      setTurns(tr.turns);
      setMessages(view?.messages ?? []);
    } catch {
      /* the lists show the load error */
    }
  }, []);

  useEffect(() => {
    void refreshLists();
  }, [refreshLists]);

  useEffect(() => {
    setError(null);
    void refreshDetail(selected);
  }, [selected, refreshDetail]);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  // Live updates. Bursts (one turn sends several frames) are coalesced into one refresh.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const touched = new Set<string>();
    const schedule = (sid?: string) => {
      if (sid) touched.add(sid);
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        void refreshLists();
        const cur = selectedRef.current;
        if (cur === null || touched.has(cur)) void refreshDetail(cur);
        touched.clear();
      }, 300);
    };
    const sock = new ChatSocket(wsUrl("/ws/admin"), {
      onMessage: (raw) => {
        const msg = raw as unknown as AdminServerMsg;
        if (msg.type === "metrics_tick") setMetrics(msg.metrics);
        else if (msg.type === "new_handoff" || msg.type === "session_updated" || msg.type === "guest_message")
          schedule(msg.session_id);
      },
      onStatus: (s) => setLive(s === "open"),
      onReconnect: () => schedule(),
      onFatal: () => setLive(false),
    });
    sock.connect();
    return () => {
      if (timer) clearTimeout(timer);
      sock.close();
    };
  }, [refreshLists, refreshDetail]);

  const savePasscode = (v: string) => {
    savePass(v);
    setPass(v);
    setError(null);
  };

  /** Run a staff action; a 401 forgets the passcode so staff can re-enter it. */
  const act = async (sid: string, fn: () => Promise<unknown>): Promise<boolean> => {
    setBusy(sid);
    setError(null);
    try {
      await fn();
      await Promise.all([refreshLists(), refreshDetail(selectedRef.current)]);
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.code === "UNAUTHORIZED") {
        savePasscode("");
        setError("Wrong passcode. Please enter it again.");
      } else {
        setError(e instanceof ApiError ? e.message : "That didn't work. Please try again.");
      }
      return false;
    } finally {
      setBusy(null);
    }
  };

  const takeover = (sid: string) => {
    setSelected(sid);
    void act(sid, () => admin.takeover(sid, pass));
  };

  const current = sessions.find((s) => s.session_id === selected) ?? null;

  return (
    <div className="mx-auto flex max-w-[1360px] flex-col gap-5 px-4 py-6 sm:px-7">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="m-0 text-2xl">Admin dashboard</h1>
          <span className={`pill ${live ? "bg-accent-soft text-accent-dark" : "bg-bubble text-muted"}`}>
            {live ? "Live" : "Connecting…"}
          </span>
        </div>
        <PasscodeBar pass={pass} onSave={savePasscode} />
      </div>
      {loadError && (
        <p role="alert" className="m-0 text-sm font-semibold text-danger">
          {loadError}
        </p>
      )}
      {error && !current && (
        <p role="alert" className="m-0 text-sm font-semibold text-danger">
          {error}
        </p>
      )}

      <KpiTiles m={metrics} />

      <div className="flex flex-wrap items-start gap-5">
        <SessionsTable rows={sessions} selected={selected} now={now} onSelect={setSelected} />
        <div className="flex flex-[1_1_320px] flex-col gap-5">
          <HandoffQueue
            items={handoffs}
            now={now}
            canAct={!!pass}
            busy={busy}
            onTakeover={takeover}
            onView={setSelected}
          />
          <Funnel f={metrics?.funnel} />
        </div>
      </div>

      {current && (
        <div className="flex flex-wrap items-start gap-5">
          <ChatPanel
            session={current}
            messages={messages}
            canAct={!!pass}
            busy={busy === current.session_id}
            error={error}
            onTakeover={() => takeover(current.session_id)}
            onHandback={() => void act(current.session_id, () => admin.handback(current.session_id, pass))}
            onSend={(text) => act(current.session_id, () => admin.message(current.session_id, pass, text))}
          />
          <div className="min-w-0 flex-[999_1_560px]">
            <TracePanel turns={turns} />
          </div>
        </div>
      )}

      <AuditLog events={events} scoped={!!selected} />
    </div>
  );
}
