import type { Breakdown, TripState } from "../api/types";

export function trip(over: Partial<TripState> = {}): TripState {
  return {
    destination: { region: "North Goa", area: null },
    check_in: "2026-12-04",
    check_out: "2026-12-06",
    date_text: "next weekend",
    dates_confirmed: false,
    nights: 2,
    guests: { adults: 3, children: 0, children_ages: [] },
    budget: { max_per_night_paise: 2_000_000, flexible: false },
    room_prefs: ["private"],
    amenities_required: [],
    amenities_nice: [],
    special_requests: [],
    addons: [],
    selected: { property_id: 1, room_type_id: 1 },
    last_presented_options: [],
    quote: null,
    hold: null,
    language: "en",
    stage: "recommend",
    missing: [],
    version: 1,
    ...over,
  };
}

export const GOLDEN: Breakdown = {
  nights: [
    { date: "2026-12-08", rate_paise: 1_850_000, rules: [] },
    { date: "2026-12-09", rate_paise: 1_850_000, rules: [] },
  ],
  units: 1,
  rooms_paise: 3_700_000,
  addons: [
    { slug: "breakfast", name: "Breakfast", unit: "per_person_per_night", unit_price_paise: 45_000, quantity: 8, amount_paise: 360_000 },
  ],
  addons_paise: 360_000,
  subtotal_paise: 4_060_000,
  tax_rate_pct: "12",
  tax_paise: 487_200,
  total_paise: 4_547_200,
  property_id: 1,
  property_name: "Casa Azul Villas",
  room_type_id: 1,
  room_name: "Private Pool Villa",
  check_in: "2026-12-08",
  check_out: "2026-12-10",
  n_nights: 2,
  tax_label: "Taxes (demo rate 12%)",
};
