import type { ReactNode } from "react";
import type { Stage, TripState } from "../api/types";
import { humanize, plural } from "../lib/format";
import { fieldText, type TripField } from "../lib/tripDiff";
import { CheckIcon } from "./Icons";

const MISSING_LABEL: Record<string, string> = {
  destination: "Destination",
  dates: "Dates",
  guests: "Number of guests",
};

interface Props {
  trip: TripState | null;
  changes: Partial<Record<TripField, string>>;
}

export default function TripPanel({ trip, changes }: Props) {
  const t = trip;
  return (
    <section className="panel p-[18px]" aria-labelledby="trip-h">
      <h2 id="trip-h" className="mb-3.5 mt-0 text-[17px] font-bold">
        Your trip
      </h2>
      {!t ? (
        <p className="m-0 text-sm text-muted">Loading…</p>
      ) : (
        <dl className="m-0 grid gap-3 text-sm">
          <Field label="Destination" value={fieldText(t, "destination")} was={changes.destination} />
          <Field
            label="Dates"
            value={
              fieldText(t, "dates") ? `${fieldText(t, "dates")} · ${plural(t.nights ?? 0, "night")}` : null
            }
            was={changes.dates}
            note={
              t.check_in && !t.dates_confirmed
                ? t.date_text
                  ? `from "${t.date_text}" · please confirm`
                  : "please confirm"
                : undefined
            }
          />
          <Field label="Guests" value={fieldText(t, "guests")} was={changes.guests} />
          <Field label="Budget" value={fieldText(t, "budget") ? `Up to ${fieldText(t, "budget")}` : null} was={changes.budget} />
          {(t.amenities_required.length > 0 || t.room_prefs.length > 0) && (
            <Item label="Must have">
              <span className="mt-1 flex flex-wrap gap-1.5">
                {[...t.amenities_required, ...t.room_prefs].map((a) => (
                  <span key={a} className="tag">
                    {humanize(a)}
                  </span>
                ))}
              </span>
            </Item>
          )}
          {t.addons.length > 0 && (
            <Item label="Add-ons">
              <span className="font-semibold">{t.addons.map(humanize).join(", ")}</span>
            </Item>
          )}
          {t.missing.length > 0 && (
            <Item label="Still to ask">
              <span className="text-muted">{t.missing.map((m) => MISSING_LABEL[m] ?? humanize(m)).join(", ")}</span>
            </Item>
          )}
        </dl>
      )}
    </section>
  );
}

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="label">{label}</dt>
      <dd className="m-0 mt-0.5">{children}</dd>
    </div>
  );
}

function Field({ label, value, was, note }: { label: string; value: string | null; was?: string; note?: string | null }) {
  return (
    <div key={value ?? "none"} className={was ? "-mx-2 animate-flash rounded-lg px-2" : undefined}>
      <dt className="label">{label}</dt>
      <dd className={`m-0 mt-0.5 font-semibold ${value ? "" : "font-normal text-muted"}`}>{value ?? "Not set yet"}</dd>
      {note && <dd className="m-0 mt-0.5 text-xs text-muted">{note}</dd>}
      {was && <dd className="m-0 mt-0.5 text-xs font-semibold text-accent">updated from {was}</dd>}
    </div>
  );
}

const STEPS: { label: string; done: Stage[] }[] = [
  { label: "Search", done: ["recommend", "quote", "hold", "paid"] },
  { label: "Quote", done: ["quote", "hold", "paid"] },
  { label: "Hold (24 h)", done: ["hold", "paid"] },
  { label: "Demo payment", done: ["paid"] },
];

export function BookingProgress({ stage }: { stage: Stage | undefined }) {
  return (
    <section className="panel p-[18px]" aria-labelledby="progress-h">
      <h2 id="progress-h" className="mb-3.5 mt-0 text-[17px] font-bold">
        Booking progress
      </h2>
      <ol className="m-0 flex list-none flex-col gap-2.5 p-0 text-sm">
        {STEPS.map((s, i) => {
          const done = !!stage && s.done.includes(stage);
          return (
            <li key={s.label} className="flex items-center gap-2.5">
              <span
                className={`flex h-[22px] w-[22px] items-center justify-center rounded-full text-xs font-bold ${
                  done ? "bg-accent text-white" : "border-2 border-[#9AA8A2] text-muted"
                }`}
              >
                {done ? <CheckIcon /> : i + 1}
              </span>
              <span className={done ? "font-semibold" : "text-muted"}>
                {s.label}
                <span className="sr-only">{done ? " (done)" : " (to do)"}</span>
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
