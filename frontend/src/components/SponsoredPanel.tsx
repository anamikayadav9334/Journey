import type { Ad } from "../api/types";

/** "For your trip" — sponsored suggestions (filled by the ads engine in Phase 9).
 *  Never part of recommendations (D7). */
export default function SponsoredPanel({ ads }: { ads: Ad[] }) {
  return (
    <aside className="flex flex-col gap-3.5" aria-labelledby="sponsored-h">
      <div className="flex items-baseline justify-between">
        <h2 id="sponsored-h" className="m-0 text-[17px] font-bold">
          For your trip
        </h2>
        <span className="text-[11px] font-bold text-sponsored">SPONSORED</span>
      </div>
      {ads.length === 0 ? (
        <div className="panel p-4 text-sm text-muted">Ideas for your trip will appear here as your plans take shape.</div>
      ) : (
        ads.map((ad, i) => (
          <article key={ad.id ?? i} className="panel flex flex-col gap-1 px-3.5 py-3">
            <span className="text-[11px] font-bold text-sponsored">Sponsored{ad.reason ? ` · ${ad.reason}` : ""}</span>
            <h3 className="m-0 font-sans text-[15px] font-bold">{ad.title}</h3>
            {ad.price_text && <span className="text-[13px] text-muted">{ad.price_text}</span>}
          </article>
        ))
      )}
      <p className="m-0 text-xs leading-relaxed text-muted">
        Sponsored cards are picked from your trip details. They never change which stay Journey recommends.
      </p>
    </aside>
  );
}
