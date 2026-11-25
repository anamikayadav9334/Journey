import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { PropertyDetail, RoomAvailability } from "../api/types";
import { formatRange, humanize, inr, parseDay, plural, toIsoDay } from "../lib/format";

const POLICY_LABEL: Record<string, string> = {
  check_in_out: "Check-in / out",
  cancellation: "Cancellation",
  children: "Children",
  extra_bed: "Extra bed",
  pets: "Pets",
  id_required: "ID",
  deposit: "Security deposit",
  payment: "Payment",
  smoking: "Smoking",
  parties: "Parties",
  min_stay: "Minimum stay",
};

const UNIT_LABEL: Record<string, string> = {
  per_stay: "per stay",
  per_night: "per night",
  per_person_per_night: "per person / night",
  per_vehicle: "per car",
};

const GRID_BG = ["bg-photo-1", "bg-photo-2", "bg-photo-3", "bg-photo-4", "bg-photo-5"];

export default function Property() {
  const { slug = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState<PropertyDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const q = {
    check_in: params.get("check_in") ?? undefined,
    check_out: params.get("check_out") ?? undefined,
    guests: Number(params.get("guests") ?? 2) || 2,
  };

  useEffect(() => {
    let live = true;
    setError(null);
    api
      .property(slug, q)
      .then((d) => live && setData(d))
      .catch((e: unknown) => live && setError(e instanceof ApiError ? e.message : "Couldn't load this property."));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, params.toString()]);

  function onDates(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setParams({
      check_in: String(f.get("check_in")),
      check_out: String(f.get("check_out")),
      guests: String(f.get("guests")),
    });
  }

  if (error && !data) {
    return (
      <div className="mx-auto max-w-[1200px] px-4 py-10 sm:px-7">
        <p role="alert" className="text-danger">
          {error}
        </p>
        <Link to="/properties">All properties</Link>
      </div>
    );
  }
  if (!data) return <p className="px-7 py-10 text-muted">Loading…</p>;

  const range = formatRange(data.check_in, data.check_out);
  const nights = Math.round((parseDay(data.check_out).getTime() - parseDay(data.check_in).getTime()) / 86400000);
  const photos = data.photos.length ? data.photos : [];
  const ask = (text: string) => `/?ask=${encodeURIComponent(text)}`;

  return (
    <div className="mx-auto flex max-w-[1200px] flex-col gap-6 px-4 py-7 sm:px-7">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="text-[13px] font-semibold text-muted">
            {data.region} · {data.area}
          </div>
          <h1 className="mb-0 mt-1 text-4xl font-bold tracking-tight">{data.name}</h1>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {data.tags.map((t) => (
              <span key={t} className="tag px-2.5 py-1">
                {humanize(t)}
              </span>
            ))}
          </div>
        </div>
        <div className="text-[13px] text-muted">Photos are illustrative</div>
      </div>

      <p className="m-0 max-w-3xl text-[15px] leading-relaxed">{data.description}</p>

      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4" aria-label="Photos">
        {[0, 1, 2, 3, 4].map((i) => (
          <div
            key={i}
            role="img"
            aria-label={photos[i] ? `Illustrative photo ${i + 1} of ${data.name}` : "Photo coming soon"}
            className={`${i === 0 ? "col-span-2 row-span-2 h-[220px] md:h-[340px]" : "h-[105px] md:h-[165px]"} rounded-2xl bg-cover bg-center ${GRID_BG[i]}`}
            style={photos[i] ? { backgroundImage: `url(${photos[i]})` } : undefined}
          />
        ))}
      </div>

      <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
        <div className="flex min-w-0 flex-1 flex-col gap-6">
          <section className="panel p-5" aria-labelledby="rooms-h">
            <h2 id="rooms-h" className="mb-1 mt-0 text-xl">
              Rooms for {range}
            </h2>
            <p className="mb-3.5 mt-0 text-[13px] text-muted">
              Live availability · {plural(data.guests, "guest")} · {plural(nights, "night")}
            </p>
            <form onSubmit={onDates} className="mb-4 flex flex-wrap items-end gap-3 text-sm">
              <label className="flex flex-col gap-1">
                <span className="label">Check-in</span>
                <input name="check_in" type="date" defaultValue={data.check_in} min={toIsoDay(new Date())}
                  className="min-h-tap rounded-xl border border-line-strong px-3" />
              </label>
              <label className="flex flex-col gap-1">
                <span className="label">Check-out</span>
                <input name="check_out" type="date" defaultValue={data.check_out}
                  className="min-h-tap rounded-xl border border-line-strong px-3" />
              </label>
              <label className="flex flex-col gap-1">
                <span className="label">Guests</span>
                <select name="guests" defaultValue={data.guests} className="min-h-tap rounded-xl border border-line-strong bg-white px-3">
                  {Array.from({ length: 12 }, (_, i) => i + 1).map((n) => (
                    <option key={n} value={n}>{n}</option>
                  ))}
                </select>
              </label>
              <button type="submit" className="btn-secondary">Update</button>
            </form>
            {error && <p role="alert" className="text-sm text-danger">{error}</p>}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[520px] border-collapse text-sm">
                <thead>
                  <tr className="text-left text-xs text-muted">
                    <th className="py-2 pr-2 font-semibold">Room</th>
                    <th className="p-2 font-semibold">Sleeps</th>
                    <th className="p-2 font-semibold">Price for {plural(nights, "night")}</th>
                    <th className="p-2 font-semibold">Status</th>
                    <th className="py-2 pl-2"><span className="sr-only">Book</span></th>
                  </tr>
                </thead>
                <tbody>
                  {data.rooms.map((r) => (
                    <RoomRow key={r.room_type_id} r={r} bookHref={ask(
                      `I'd like the ${r.name} at ${data.name}, ${range}, for ${plural(data.guests, "guest")}.`,
                    )} />
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mb-0 mt-3 text-xs text-muted">Prices before taxes (demo rate {data.tax_rate_pct}%).</p>
          </section>

          <section className="panel p-5" aria-labelledby="pol-h">
            <h2 id="pol-h" className="mb-3.5 mt-0 text-xl">House policies</h2>
            {Object.keys(data.policies).length === 0 ? (
              <p className="m-0 text-sm text-muted">The property hasn't listed its policies. Ask Journey and we'll check with them.</p>
            ) : (
              <dl className="m-0 grid gap-x-6 gap-y-3.5 text-sm sm:grid-cols-2">
                {Object.entries(data.policies).map(([k, v]) => (
                  <div key={k}>
                    <dt className="label">{POLICY_LABEL[k] ?? humanize(k)}</dt>
                    <dd className="m-0 mt-0.5">{v}</dd>
                  </div>
                ))}
              </dl>
            )}
          </section>
        </div>

        <aside className="flex flex-col gap-4 lg:w-[320px]">
          <section className="panel p-5" aria-labelledby="addons-h">
            <h2 id="addons-h" className="mb-3.5 mt-0 text-xl">Add-ons</h2>
            <ul className="m-0 flex list-none flex-col gap-3 p-0 text-sm">
              {data.addons.map((a) => (
                <li key={a.slug} className="flex justify-between gap-3">
                  <span>{a.name}</span>
                  <span className="whitespace-nowrap text-muted">
                    {inr(a.price_paise)} {UNIT_LABEL[a.unit] ?? ""}
                  </span>
                </li>
              ))}
            </ul>
          </section>
          <section className="flex flex-col gap-2.5 rounded-2xl bg-accent-soft p-5">
            <h2 className="m-0 text-lg text-accent-dark">Questions about this stay?</h2>
            <p className="m-0 text-sm leading-relaxed text-accent-dark">
              Journey answers from this page's data, and checks with the property when something isn't listed.
            </p>
            <Link to={ask(`Tell me about ${data.name}.`)} className="btn-primary">
              Ask Journey
            </Link>
          </section>
        </aside>
      </div>
    </div>
  );
}

function RoomRow({ r, bookHref }: { r: RoomAvailability; bookHref: string }) {
  const status = !r.fits_guests
    ? { text: `Sleeps ${r.sleeps}`, cls: "bg-ground text-muted" }
    : r.available
      ? { text: "Available", cls: "bg-accent-soft text-accent-dark" }
      : { text: "Sold out", cls: "bg-danger-bg text-danger" };
  return (
    <tr className="border-t border-line">
      <td className="py-3 pr-2">
        <div className="font-bold">{r.name}</div>
        <div className="text-xs text-muted">
          {plural(r.bedrooms, "bedroom")} · {r.amenities.slice(0, 3).map(humanize).join(" · ")}
        </div>
      </td>
      <td className="p-2">{r.sleeps}</td>
      <td className="p-2 font-semibold">{inr(r.rooms_total_paise)}</td>
      <td className="p-2">
        <span className={`rounded-full px-2 py-[3px] text-xs font-bold ${status.cls}`}>{status.text}</span>
      </td>
      <td className="py-3 pl-2 text-right">
        {r.available && r.fits_guests ? (
          <Link to={bookHref} className="font-bold">Book in chat</Link>
        ) : (
          <span className="text-[13px] text-muted" aria-hidden="true">—</span>
        )}
      </td>
    </tr>
  );
}
