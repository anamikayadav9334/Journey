import { useEffect, useMemo } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import ChatThread from "../components/ChatThread";
import ChipRow from "../components/ChipRow";
import Composer from "../components/Composer";
import SponsoredPanel from "../components/SponsoredPanel";
import TripPanel, { BookingProgress } from "../components/TripPanel";
import { chipIntent } from "../lib/chips";
import { ChatProvider, useChat } from "../state/ChatContext";
import { currentChips } from "../state/chatReducer";

export default function Chat() {
  return (
    <ChatProvider>
      <ChatScreen />
    </ChatProvider>
  );
}

const CONNECTION_TEXT = {
  connecting: "Connecting…",
  reconnecting: "Reconnecting… your messages will be sent when we're back.",
  closed: "Disconnected.",
  open: null,
} as const;

function ChatScreen() {
  const { state, sendText, sendAction, sendPhoto, newChat, clearChanges } = useChat();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const prefill = params.get("ask") ?? "";

  // "updated from X" notes fade after a while
  useEffect(() => {
    if (Object.keys(state.changes).length === 0) return;
    const t = setTimeout(clearChanges, 8000);
    return () => clearTimeout(t);
  }, [state.changes, clearChanges]);

  const chips = useMemo(() => currentChips(state), [state]);

  function onChip(label: string) {
    const intent = chipIntent(label, state.trip);
    if (intent.kind === "navigate") navigate(intent.to);
    else if (intent.kind === "action") sendAction(intent.action, intent.payload);
    else sendText(intent.text);
  }

  function onSend(text: string) {
    sendText(text);
    if (prefill) setParams({}, { replace: true });
  }

  if (state.phase === "full" || state.phase === "error") {
    return (
      <div className="mx-auto max-w-lg px-4 py-16 text-center">
        <h1 className="text-2xl font-bold">{state.phase === "full" ? "The demo is busy" : "This chat has ended"}</h1>
        <p className="text-muted">{state.error}</p>
        <button type="button" className="btn-primary mt-4" onClick={newChat}>
          {state.phase === "full" ? "Try again" : "Start a new chat"}
        </button>
      </div>
    );
  }

  const banner = CONNECTION_TEXT[state.connection];
  return (
    <div className="flex flex-col gap-5 px-4 py-5 lg:grid lg:grid-cols-[minmax(220px,280px)_minmax(0,1fr)_minmax(240px,300px)] lg:items-start lg:px-7">
      <div className="order-2 flex flex-col gap-4 lg:order-1">
        <TripPanel trip={state.trip} changes={state.changes} />
        <BookingProgress stage={state.trip?.stage} />
      </div>

      <section
        className="panel order-1 flex min-h-[70vh] min-w-0 flex-col lg:order-2 lg:h-[calc(100vh-150px)] lg:min-h-[560px]"
        aria-label="Chat with Journey"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3.5">
          <div>
            <h1 className="m-0 font-sans text-[15px] font-bold">Chat with Journey</h1>
            <p className="m-0 text-xs text-muted">Every price and detail comes from live property data</p>
          </div>
          <button type="button" onClick={newChat} className="min-h-tap text-[13px] font-semibold text-accent">
            New chat
          </button>
        </div>
        {banner && state.phase === "ready" && (
          <p role="status" className="m-0 bg-sponsored-bg px-5 py-2 text-xs font-semibold text-sponsored">
            {banner}
          </p>
        )}
        <ChatThread
          messages={state.messages}
          trip={state.trip}
          typing={state.typing}
          queuedEta={state.queuedEta}
          onAction={sendAction}
        />
        <ChipRow chips={chips} onPick={onChip} />
        <Composer
          onSend={onSend}
          onSendPhoto={sendPhoto}
          initial={prefill}
          disabled={state.phase !== "ready"}
        />
      </section>

      <div className="order-3">
        <SponsoredPanel ads={state.ads} />
      </div>
    </div>
  );
}
