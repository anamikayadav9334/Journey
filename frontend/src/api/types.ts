// Mirrors the backend contract (spec section 18). Money is always integer paise.

export type Stage = "discover" | "recommend" | "quote" | "hold" | "paid" | "human";

export interface NightLine {
  date: string;
  rate_paise: number;
  rules: string[];
}

export interface AddonLine {
  slug: string;
  name: string;
  unit: string;
  unit_price_paise: number;
  quantity: number;
  amount_paise: number;
}

export interface Breakdown {
  nights: NightLine[];
  units: number;
  rooms_paise: number;
  addons: AddonLine[];
  addons_paise: number;
  subtotal_paise: number;
  tax_rate_pct: string;
  tax_paise: number;
  total_paise: number;
  property_id: number;
  property_name: string;
  room_type_id: number;
  room_name: string;
  check_in: string;
  check_out: string;
  n_nights: number;
  tax_label: string;
}

export interface PresentedOption {
  rank: number;
  property_id: number;
  room_type_id: number;
  label: string;
}

export interface TripState {
  destination: { region: string | null; area: string | null };
  check_in: string | null;
  check_out: string | null;
  date_text: string | null;
  dates_confirmed: boolean;
  nights: number | null;
  guests: { adults: number | null; children: number; children_ages: number[] };
  budget: { max_per_night_paise: number | null; flexible: boolean };
  room_prefs: string[];
  amenities_required: string[];
  amenities_nice: string[];
  special_requests: string[];
  addons: string[];
  selected: { property_id: number | null; room_type_id: number | null };
  last_presented_options: PresentedOption[];
  quote: { quote_id: string; total_paise: number; breakdown: Breakdown; valid_until: string } | null;
  hold: { hold_id: string; status: string; expires_at: string } | null;
  language: "en" | "hinglish";
  stage: Stage;
  missing: string[];
  version: number;
}

export interface CardAction {
  label: string;
  action: string; // "hold" | "link" | ...
  payload: Record<string, unknown>;
}

export interface Card {
  kind: "property" | "price" | "hold" | "booking";
  property_id: number | null;
  room_type_id: number | null;
  title: string;
  subtitle: string;
  photo_url: string | null;
  match: "exact" | "similar" | "recommended";
  breakdown?: Breakdown;
  total_paise?: number;
  actions: CardAction[];
  link: string;
}

export interface Ad {
  id?: number;
  kind: string;
  title: string;
  body: string;
  price_text: string | null;
  reason?: string;
}

// ---------------------------------------------------------------- WebSocket protocol

export type ClientMsg =
  | { type: "guest_message"; client_msg_id: string; text: string; image_id?: string; voice?: boolean }
  | { type: "action"; client_msg_id: string; action: string; payload: Record<string, unknown> }
  | { type: "ping" };

export type ServerMsg =
  | { type: "ack"; client_msg_id: string; duplicate?: boolean }
  | { type: "typing" }
  | { type: "queued"; eta_s: number }
  | { type: "assistant_message"; turn_id: string | null; text: string; cards: Card[]; chips: string[]; tools?: string[] }
  | { type: "state"; state: TripState }
  | { type: "ads"; ads: Ad[] }
  | { type: "staff_joined"; name: string }
  | { type: "staff_message"; text: string }
  | { type: "staff_left" }
  | { type: "error"; code: string; message: string; client_msg_id?: string }
  | { type: "pong" };

// ---------------------------------------------------------------- REST

export interface StoredMessage {
  role: "guest" | "assistant" | "staff" | "system";
  text: string;
  turn_id: string | null;
  payload: { chips?: string[]; cards?: Card[]; tools?: string[]; image_url?: string } | null;
  created_at: string;
}

export interface SessionView {
  session_id: string;
  mode: "ai" | "human";
  status: "active" | "closed";
  state: TripState;
  messages: StoredMessage[];
}

export interface PropertySummary {
  slug: string;
  name: string;
  region: string;
  area: string;
  tags: string[];
  hero_photo: string | null;
  from_price_paise: number | null;
  rooms: number;
}

export interface RoomAvailability {
  room_type_id: number;
  slug: string;
  name: string;
  description: string;
  sleeps: number;
  bedrooms: number;
  beds: string;
  amenities: string[];
  photos: string[];
  fits_guests: boolean;
  available: boolean;
  units_free: number;
  rooms_total_paise: number;
  nightly_paise: number[];
}

export interface PropertyDetail {
  slug: string;
  name: string;
  region: string;
  area: string;
  description: string;
  tags: string[];
  amenities: string[];
  hero_photo: string | null;
  photos: string[];
  policies: Record<string, string>;
  addons: { slug: string; name: string; unit: string; price_paise: number; description: string }[];
  check_in: string;
  check_out: string;
  guests: number;
  tax_rate_pct: number;
  rooms: RoomAvailability[];
}

export interface HoldView {
  hold_id: string;
  session_id: string;
  status: "active" | "expired" | "paid" | "cancelled";
  expires_at: string;
  check_in: string;
  check_out: string;
  total_paise: number;
  total_text: string;
  breakdown: Breakdown;
  guests: { adults: number; children: number; children_ages: number[] };
  booking_reference: string | null;
  payment?: "success" | "failed";
}

export interface DevPhoto {
  file: string;
  url: string;
  pixabay_id: number;
  page_url: string;
  photographer: string;
  tags: string;
  query: string;
}
