import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { HoldView } from "../api/types";
import PriceBreakdown from "../components/PriceBreakdown";
import { countdown, formatDateTimeIST, formatRange, guestsText } from "../lib/format";

export default function Checkout() {
  const { holdId = "" } = useParams();
  const [hold, setHold] = useState<HoldView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "fail"; text: string } | null>(null);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    api.hold(holdId).then(setHold).catch((e: unknown) => setError(e instanceof ApiError ? e.message : "Couldn't load your hold."));
  }, [holdId]);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  async function pay(outcome: "success" | "fail") {
    setBusy(true);
    setNotice(null);
    try {
      const r = await api.pay(holdId, outcome);
      setHold(r);
      setNotice(
        r.status === "paid"
          ? { kind: "ok", text: `Payment received (demo). Booking reference ${r.booking_reference}.` }
          : { kind: "fail", text: "The payment didn't go through (demo). Your hold is still active, so you can try again." },
      );
    } catch (e) {
      setNotice({ kind: "fail", text: e instanceof ApiError ? e.message : "Payment failed. Please try again." });
    } finally {
      setBusy(false);
    }
  }

  if (error) {
    return (
      <div className="mx-auto max-w-xl px-4 py-10">
        <p role="alert" className="text-danger">{error}</p>
        <Link to="/">Back to chat</Link>
      </div>
    );
  }
  if (!hold) return <p className="px-7 py-10 text-muted">Loading…</p>;

  const b = hold.breakdown;
  const left = countdown(hold.expires_at, now);
  const status = hold.status === "active" && !left ? "expired" : hold.status;

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-5 px-4 py-8">
      <div>
        <Link to="/" className="text-sm font-semibold">← Back to chat</Link>
        <h1 className="mb-0 mt-3 text-3xl font-bold">Checkout</h1>
        <p className="mt-1 text-sm text-muted">Demo payment: no money is charged and no card is needed.</p>
      </div>

      <section className="panel flex flex-col gap-3 p-5" aria-labelledby="sum-h">
        <h2 id="sum-h" className="m-0 text-xl">
          {b.room_name} · {b.property_name}
        </h2>
        <p className="m-0 text-sm text-muted">
          {formatRange(hold.check_in, hold.check_out)} · {guestsText(hold.guests)}
          {b.units > 1 ? ` · ${b.units} rooms` : ""}
        </p>
        <PriceBreakdown b={b} />
      </section>

      {status === "paid" ? (
        <section className="rounded-2xl border border-accent bg-accent-soft p-5" role="status">
          <h2 className="m-0 text-xl text-accent-dark">You're booked!</h2>
          <p className="mb-0 mt-2 text-accent-dark">
            Booking reference <strong className="font-mono">{hold.booking_reference}</strong>
          </p>
        </section>
      ) : status === "expired" ? (
        <section className="rounded-2xl border border-danger bg-danger-bg p-5" role="alert">
          <h2 className="m-0 text-xl text-danger">This hold has expired</h2>
          <p className="mb-0 mt-2">Ask Journey to check availability again.</p>
        </section>
      ) : (
        <section className="panel flex flex-col gap-3 p-5" aria-labelledby="pay-h">
          <h2 id="pay-h" className="m-0 text-xl">Pay (demo)</h2>
          <p className="m-0 text-sm">
            Held until <strong>{formatDateTimeIST(hold.expires_at)}</strong>
            {left && <span className="text-muted"> · {left} left</span>}
          </p>
          <div className="flex flex-wrap gap-2.5">
            <button type="button" className="btn-primary" disabled={busy} onClick={() => pay("success")}>
              Pay {hold.total_text} (demo success)
            </button>
            <button type="button" className="btn-secondary" disabled={busy} onClick={() => pay("fail")}>
              Simulate a failed payment
            </button>
          </div>
        </section>
      )}

      {notice && (
        <p role={notice.kind === "fail" ? "alert" : "status"}
           className={`m-0 rounded-xl px-4 py-3 text-sm font-semibold ${notice.kind === "ok" ? "bg-accent-soft text-accent-dark" : "bg-danger-bg text-danger"}`}>
          {notice.text}
        </p>
      )}
    </div>
  );
}
