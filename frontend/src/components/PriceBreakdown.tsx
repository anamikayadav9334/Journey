import type { Breakdown } from "../api/types";
import { inr, plural } from "../lib/format";

/** Itemised price exactly as the pricing engine returned it (no maths in the UI). */
export default function PriceBreakdown({ b }: { b: Breakdown }) {
  const rates = Array.from(new Set(b.nights.map((n) => n.rate_paise)));
  const units = b.units > 1 ? ` × ${b.units} rooms` : "";
  const roomLabel =
    rates.length === 1
      ? `${inr(rates[0])} × ${plural(b.n_nights, "night")}${units}`
      : `Rooms · ${plural(b.n_nights, "night")}${units}`;
  return (
    <table className="w-full border-collapse text-sm">
      <caption className="sr-only">Price breakdown</caption>
      <tbody>
        <tr>
          <td className="py-1 text-muted">{roomLabel}</td>
          <td className="py-1 text-right">{inr(b.rooms_paise)}</td>
        </tr>
        {b.addons.map((a) => (
          <tr key={a.slug}>
            <td className="py-1 text-muted">
              {a.name}
              {a.quantity > 1 ? ` · ${a.quantity} × ${inr(a.unit_price_paise)}` : ""}
            </td>
            <td className="py-1 text-right">{inr(a.amount_paise)}</td>
          </tr>
        ))}
        <tr>
          <td className="py-1 text-muted">{b.tax_label}</td>
          <td className="py-1 text-right">{inr(b.tax_paise)}</td>
        </tr>
        <tr>
          <td className="border-t border-line pt-2 font-bold">Total</td>
          <td className="border-t border-line pt-2 text-right font-bold">{inr(b.total_paise)}</td>
        </tr>
      </tbody>
    </table>
  );
}
