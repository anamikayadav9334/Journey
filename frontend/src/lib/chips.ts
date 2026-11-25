// What tapping a reply chip does. Booking chips become structured actions (no LLM call,
// spec 7.1 "action" route); "Pay now" opens checkout; everything else is sent as text.

import type { TripState } from "../api/types";

export type ChipIntent =
  | { kind: "action"; action: string; payload: Record<string, unknown> }
  | { kind: "navigate"; to: string }
  | { kind: "text"; text: string };

const ADDON_CHIPS: Record<string, string> = {
  breakfast: "breakfast",
  "airport pickup": "airport-pickup",
  "late checkout": "late-checkout",
  "early check-in": "early-checkin",
  "private chef": "private-chef-dinner",
  "anniversary decor": "anniversary-decor",
};

export function chipIntent(label: string, trip: TripState | null): ChipIntent {
  const l = label.toLowerCase();
  const hold = trip?.hold;
  if (/pay now|pay \(demo\)|checkout/.test(l) && hold && hold.status === "active") {
    return { kind: "navigate", to: `/checkout/${hold.hold_id}` };
  }
  const isHoldChip = /\bhold\b/.test(l) && !/other|second|cheaper/.test(l);
  if (isHoldChip && trip?.quote && !(hold && hold.status === "active")) {
    return { kind: "action", action: "hold", payload: { quote_id: trip.quote.quote_id } };
  }
  if (l.startsWith("add ") && trip?.quote) {
    for (const [words, slug] of Object.entries(ADDON_CHIPS)) {
      if (l.includes(words)) return { kind: "action", action: "add_addon", payload: { slug } };
    }
  }
  return { kind: "text", text: label };
}
