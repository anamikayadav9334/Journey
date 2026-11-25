import { useEffect, useRef } from "react";
import type { TripState } from "../api/types";
import type { ChatMessage } from "../state/chatReducer";
import MessageBubble from "./MessageBubble";

interface Props {
  messages: ChatMessage[];
  trip: TripState | null;
  typing: boolean;
  queuedEta: number | null;
  onAction: (action: string, payload: Record<string, unknown>) => void;
}

export default function ChatThread({ messages, trip, typing, queuedEta, onAction }: Props) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages.length, typing]);

  return (
    <div className="flex flex-1 flex-col gap-[18px] overflow-y-auto p-5" aria-live="polite" aria-relevant="additions">
      {messages.length === 0 && !typing && (
        <div className="m-auto max-w-sm text-center text-muted">
          <p className="m-0 font-heading text-lg font-bold text-ink">Where to next?</p>
          <p className="mt-2 text-sm">
            Tell Journey about your trip: where, when and who's coming. Try "Villa in North Goa next weekend for 3
            friends".
          </p>
        </div>
      )}
      {messages.map((m) => (
        <MessageBubble key={m.id} msg={m} trip={trip} onAction={onAction} />
      ))}
      {typing && <TypingIndicator queuedEta={queuedEta} />}
      <div ref={end} />
    </div>
  );
}

export function TypingIndicator({ queuedEta }: { queuedEta: number | null }) {
  return (
    <div className="flex items-center gap-2 self-start rounded-[18px_18px_18px_4px] bg-bubble px-4 py-3" role="status">
      <span className="flex gap-1" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <span
            key={i}
            className="h-2 w-2 animate-blink rounded-full bg-muted"
            style={{ animationDelay: `${i * 0.15}s` }}
          />
        ))}
      </span>
      <span className="text-sm text-muted">
        {queuedEta != null ? "Journey is thinking…" : <span className="sr-only">Journey is typing</span>}
      </span>
    </div>
  );
}
