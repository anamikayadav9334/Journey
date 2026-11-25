import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { PropertySummary } from "../api/types";
import { humanize, inr } from "../lib/format";

const PHOTO_BG = ["bg-photo-1", "bg-photo-2", "bg-photo-3", "bg-photo-4", "bg-photo-5"];

export default function Properties() {
  const [items, setItems] = useState<PropertySummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .properties()
      .then((r) => setItems(r.properties))
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <div className="mx-auto flex max-w-[1200px] flex-col gap-6 px-4 py-7 sm:px-7">
      <div>
        <h1 className="m-0 text-4xl font-bold tracking-tight">Our stays</h1>
        <p className="mt-1 text-muted">Six fictional properties for this demo. Ask Journey to find the right one.</p>
      </div>
      {error && <p role="alert" className="text-danger">{error}</p>}
      {!items && !error && <p className="text-muted">Loading…</p>}
      <ul className="m-0 grid list-none gap-5 p-0 sm:grid-cols-2 lg:grid-cols-3">
        {items?.map((p, i) => (
          <li key={p.slug} className="panel overflow-hidden">
            <div
              className={`h-40 bg-cover bg-center ${PHOTO_BG[i % PHOTO_BG.length]}`}
              style={p.hero_photo ? { backgroundImage: `url(${p.hero_photo})` } : undefined}
              role="img"
              aria-label={`Illustrative photo of ${p.name}`}
            />
            <div className="flex flex-col gap-2 p-4">
              <span className="label">
                {p.region} · {p.area}
              </span>
              <h2 className="m-0 text-xl">
                <Link to={`/property/${p.slug}`} className="text-ink no-underline hover:text-accent">
                  {p.name}
                </Link>
              </h2>
              <span className="flex flex-wrap gap-1.5">
                {p.tags.slice(0, 4).map((t) => (
                  <span key={t} className="tag">
                    {humanize(t)}
                  </span>
                ))}
              </span>
              {p.from_price_paise != null && (
                <span className="text-sm text-muted">From {inr(p.from_price_paise)} / night</span>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
