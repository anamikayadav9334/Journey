// "updated from X" notes for the trip panel: which fields changed, and their old value.

import type { TripState } from "../api/types";
import { formatRange, guestsText, inr } from "./format";

export type TripField = "destination" | "dates" | "guests" | "budget";

export function fieldText(t: TripState, f: TripField): string | null {
  switch (f) {
    case "destination":
      return t.destination.area ?? t.destination.region;
    case "dates":
      return t.check_in && t.check_out ? formatRange(t.check_in, t.check_out) : null;
    case "guests":
      return guestsText(t.guests);
    case "budget":
      return t.budget.max_per_night_paise != null ? `${inr(t.budget.max_per_night_paise)} / night` : null;
  }
}

/** Fields whose display text changed from a previous non-empty value -> that old value. */
export function tripChanges(prev: TripState | null, next: TripState): Partial<Record<TripField, string>> {
  if (!prev) return {};
  const out: Partial<Record<TripField, string>> = {};
  for (const f of ["destination", "dates", "guests", "budget"] as TripField[]) {
    const before = fieldText(prev, f);
    const after = fieldText(next, f);
    if (before && before !== after) out[f] = before;
  }
  return out;
}
