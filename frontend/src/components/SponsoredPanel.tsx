import { Link } from "react-router-dom";
import type { Ad } from "../api/types";

interface Props {
  ads: Ad[];
  /** "Add to trip" on an upsell: structured action -> re-price, no LLM. */
  onAction?: (action: string, payload: Record<string, unknown>) => void;
  /** "Ask Journey about it": sends a guest message. */
  onAsk?: (text: string) => void;
  /** Sponsored card clicked (logged as ad_clicked). */
  onAdClick?: (ad: Ad) => void;
  /** A hold or payment is in progress: add-ons can't change the price any more. */
  locked?: boolean;
}

/** "For your trip": add-ons for the quoted stay + sponsored suggestions.
 *  Sponsored cards come from rules on your trip details and never change ranking (D7). */
export default function SponsoredPanel({ ads, onAction, onAsk, onAdClick, locked = false }: Props) {
  const upsells = ads.filter((a) => a.kind === "upsell");
  const sponsored = ads.filter((a) => a.kind !== "upsell");
  return (
    <aside className="flex flex-col gap-3.5" aria-labelledby="sponsored-h">
      <div className="flex items-baseline justify-between">
        <h2 id="sponsored-h" className="m-0 text-[17px] font-bold">
          For your trip
        </h2>
        {sponsored.length > 0 && <span className="text-[11px] font-bold text-sponsored">SPONSORED</span>}
      </div>
      {ads.length === 0 && (
        <div className="panel p-4 text-sm text-muted">Ideas for your trip will appear here as your plans take shape.</div>
      )}

      {upsells.map((ad) => (
        <article key={`u-${ad.slug}`} className="panel flex flex-col gap-1.5 px-3.5 py-3">
          <span className="text-[11px] font-bold text-accent-dark">{ad.reason ?? "Add to your stay"}</span>
          <h3 className="m-0 font-sans text-[15px] font-bold">{ad.title}</h3>
          {ad.body && <p className="m-0 text-[13px] leading-snug text-muted">{ad.body}</p>}
          {ad.price_text && <span className="text-[13px] font-semibold">{ad.price_text}</span>}
          {ad.action && onAction && (
            <button
              type="button"
              className="btn-secondary mt-1 self-start"
              disabled={locked}
              title={locked ? "Your room is already on hold" : undefined}
              onClick={() => onAction(ad.action!.action, ad.action!.payload)}
            >
              {ad.action.label}
            </button>
          )}
        </article>
      ))}

      {sponsored.map((ad, i) => (
        <article key={ad.id ?? `s-${i}`} className="panel flex flex-col overflow-hidden">
          {ad.photo_url && (
            <img src={ad.photo_url} alt="" className="h-28 w-full object-cover" loading="lazy" />
          )}
          <div className="flex flex-col gap-1 px-3.5 py-3">
            <span className="text-[11px] font-bold text-sponsored">Sponsored{ad.reason ? ` · ${ad.reason}` : ""}</span>
            <h3 className="m-0 font-sans text-[15px] font-bold">{ad.title}</h3>
            {ad.body && <p className="m-0 text-[13px] leading-snug text-muted">{ad.body}</p>}
            {ad.price_text && <span className="text-[13px] font-semibold">{ad.price_text}</span>}
            {ad.kind === "property" && (
              <div className="mt-1 flex flex-wrap gap-2">
                {onAsk && (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => {
                      onAdClick?.(ad);
                      onAsk(`Tell me about ${ad.title.split(",")[0]}`);
                    }}
                  >
                    Ask Journey about it
                  </button>
                )}
                {ad.link && (
                  <Link to={ad.link} className="btn-secondary" onClick={() => onAdClick?.(ad)}>
                    View property
                  </Link>
                )}
              </div>
            )}
          </div>
        </article>
      ))}
      <p className="m-0 text-xs leading-relaxed text-muted">
        Sponsored cards are picked from your trip details. They never change which stay Journey recommends.
      </p>
    </aside>
  );
}
