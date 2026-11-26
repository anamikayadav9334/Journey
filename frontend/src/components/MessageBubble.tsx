import type { TripState } from "../api/types";
import type { ChatMessage } from "../state/chatReducer";
import PropertyCard from "./PropertyCard";

interface Props {
  msg: ChatMessage;
  trip: TripState | null;
  onAction: (action: string, payload: Record<string, unknown>) => void;
}

export default function MessageBubble({ msg, trip, onAction }: Props) {
  if (msg.role === "system") {
    return <p className="m-0 self-center text-center text-xs font-semibold text-muted">{msg.text}</p>;
  }
  if (msg.role === "guest") {
    return (
      <div className="flex max-w-[85%] flex-col items-end gap-1 self-end sm:max-w-[72%]">
        {msg.imageUrl && (
          <img src={msg.imageUrl} alt="Photo you sent" className="h-36 w-56 rounded-[14px] object-cover" loading="lazy" />
        )}
        {msg.text && (
          <div className="whitespace-pre-wrap rounded-[18px_18px_4px_18px] bg-accent px-4 py-3 text-[15px] leading-relaxed text-white">
            {msg.text}
          </div>
        )}
        {msg.pending && <span className="text-[11px] text-muted">Sending…</span>}
        {msg.failed && (
          <span role="alert" className="text-xs font-semibold text-danger">
            {msg.failed}
          </span>
        )}
      </div>
    );
  }
  const isStaff = msg.role === "staff";
  return (
    <div className="flex w-full max-w-[92%] flex-col gap-2 self-start sm:max-w-[560px]">
      {isStaff && <span className="text-xs font-bold text-accent-dark">{msg.staffName}</span>}
      {msg.text && (
        <div
          className={`whitespace-pre-wrap rounded-[18px_18px_18px_4px] px-4 py-3 text-[15px] leading-relaxed ${
            isStaff ? "border border-accent bg-accent-soft" : "bg-bubble"
          }`}
        >
          {msg.text}
        </div>
      )}
      {msg.cards.map((c, i) => (
        <PropertyCard key={`${c.kind}-${c.room_type_id}-${i}`} card={c} trip={trip} onAction={onAction} />
      ))}
      {msg.tools.length > 0 && (
        <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0 text-[11px] text-muted" aria-label="Data sources used">
          {msg.tools.map((t) => (
            <li key={t} className="rounded-full border border-line px-2 py-0.5">
              {t}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
