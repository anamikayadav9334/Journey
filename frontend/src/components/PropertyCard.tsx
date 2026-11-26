import { Link } from "react-router-dom";
import type { Card, TripState } from "../api/types";
import { inr } from "../lib/format";
import PriceBreakdown from "./PriceBreakdown";

const BADGE: Record<Card["match"], string> = {
  exact: "Exact match",
  similar: "Similar style",
  recommended: "Recommended",
};

interface Props {
  card: Card;
  trip: TripState | null;
  onAction: (action: string, payload: Record<string, unknown>) => void;
}

export default function PropertyCard({ card, trip, onAction }: Props) {
  if (card.kind === "hold") return <HoldCard card={card} />;
  const [property, room] = card.title.split(" · ");
  const quoteId = card.actions.find((a) => a.action === "hold")?.payload.quote_id as string | undefined;
  const activeHold = trip?.hold?.status === "active";
  const isCurrentQuote = !!quoteId && trip?.quote?.quote_id === quoteId;

  return (
    <article className="overflow-hidden rounded-2xl border border-line bg-white">
      <div
        className="flex h-40 items-end bg-photo-1 bg-cover bg-center p-2.5"
        style={card.photo_url ? { backgroundImage: `url(${card.photo_url})` } : undefined}
      >
        <span className="rounded-md bg-white px-2 py-[3px] text-[11px] font-semibold text-[#3F5049]">
          Illustrative photo{room ? ` · ${room}` : ""}
        </span>
      </div>
      <div className="flex flex-col gap-2.5 px-4 py-3.5">
        <div className="flex flex-wrap justify-between gap-3">
          <div>
            <h3 className="m-0 text-lg">{room ?? card.title}</h3>
            <p className="m-0 text-[13px] text-muted">{room ? `${property} · ${card.subtitle}` : card.subtitle}</p>
          </div>
          <span className="self-start rounded-full bg-accent-soft px-2.5 py-1 text-xs font-bold text-accent-dark">
            {BADGE[card.match]}
          </span>
        </div>
        {card.breakdown ? (
          <PriceBreakdown b={card.breakdown} />
        ) : card.total_paise != null ? (
          <p className="m-0 font-bold">Total {inr(card.total_paise)}</p>
        ) : null}
        <div className="flex flex-wrap gap-2.5">
          {quoteId && (
            <button
              type="button"
              className="btn-primary"
              disabled={activeHold}
              title={activeHold ? "You already have a room on hold" : undefined}
              onClick={() => onAction("hold", { quote_id: quoteId })}
            >
              {isCurrentQuote || !trip?.quote ? "Hold for 24 hours" : "Hold this one"}
            </button>
          )}
          <Link to={card.link} className="btn-secondary">
            View property
          </Link>
        </div>
      </div>
    </article>
  );
}

function HoldCard({ card }: { card: Card }) {
  return (
    <article className="flex flex-col gap-2 rounded-2xl border border-accent bg-accent-soft p-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="m-0 text-lg text-accent-dark">{card.title}</h3>
        {card.total_paise != null && <span className="font-bold">{inr(card.total_paise)}</span>}
      </div>
      <p className="m-0 text-sm text-accent-dark">{card.subtitle}</p>
      <div>
        <Link to={card.link} className="btn-primary">
          Pay now (demo)
        </Link>
      </div>
    </article>
  );
}
