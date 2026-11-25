// Display helpers. Amounts are integer paise; dates are "YYYY-MM-DD" (IST calendar dates).

const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** 4547200 -> "₹45,472" (Indian digit grouping, whole rupees). */
export function inr(paise: number): string {
  return `₹${inrFmt.format(Math.round(paise / 100))}`;
}

/** Parse "YYYY-MM-DD" as a calendar date (no timezone shift). */
export function parseDay(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function toIsoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Fri 4 – Sun 6 Dec" (same format the backend echoes to guests). */
export function formatRange(checkIn: string, checkOut: string): string {
  const a = parseDay(checkIn);
  const b = parseDay(checkOut);
  const sameMonth = a.getMonth() === b.getMonth() && a.getFullYear() === b.getFullYear();
  const left = `${WD[a.getDay()]} ${a.getDate()}${sameMonth ? "" : ` ${MON[a.getMonth()]}`}`;
  return `${left} – ${WD[b.getDay()]} ${b.getDate()} ${MON[b.getMonth()]}`;
}

/** "Fri 27 Nov, 11:49 pm" in IST. */
export function formatDateTimeIST(iso: string): string {
  return new Date(iso).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** "private_pool" -> "Private pool" */
export function humanize(slug: string): string {
  const s = slug.replace(/[_-]+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function guestsText(g: { adults: number | null; children: number; children_ages: number[] }): string | null {
  if (g.adults == null) return null;
  const kids = Math.max(g.children, g.children_ages.length);
  const adults = plural(g.adults, "adult");
  if (!kids) return adults;
  return `${adults}, ${kids} ${kids === 1 ? "child" : "children"}`;
}

/** "2:35:07" style countdown to an ISO instant; null when passed. */
export function countdown(untilIso: string, now: number = Date.now()): string | null {
  const ms = new Date(untilIso).getTime() - now;
  if (ms <= 0) return null;
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${h}:${p(m)}:${p(sec)}`;
}
