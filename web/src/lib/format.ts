// Figures as the bank's documents print them: Indian digit grouping (12,34,56,789.50), a unit on every figure,
// money in crore where it is large. Values arrive as strings so no digit is lost; they are turned into numbers
// only to be printed.

const CRORE = 1e7;
const LAKH = 1e5;

const grouped = new Map<string, Intl.NumberFormat>();
function nf(min: number, max: number) {
  const key = `${min}-${max}`;
  let f = grouped.get(key);
  if (!f) {
    f = new Intl.NumberFormat("en-IN", { minimumFractionDigits: min, maximumFractionDigits: max });
    grouped.set(key, f);
  }
  return f;
}

/** The engine's store writes decimals and dates as {"$decimal": "20"} or {"$date": "2026-11-02"}. */
export function unwrap(value: unknown): unknown {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const o = value as Record<string, unknown>;
    if ("$decimal" in o) return o.$decimal;
    if ("$date" in o) return o.$date;
    if ("$datetime" in o) return o.$datetime;
  }
  return value;
}

export function toNumber(raw: unknown): number | null {
  const value = unwrap(raw);
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string") {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

/** 12,34,567 or 12,34,567.89 */
export function indian(value: unknown, places = 0): string {
  const n = toNumber(value);
  if (n === null) return "—";
  return nf(places, places).format(n);
}

/** ₹246.00 cr, ₹4.10 lakh, ₹410 */
export function money(value: unknown, opts: { places?: number; unit?: "auto" | "crore" | "lakh" | "rupee" } = {}) {
  const n = toNumber(value);
  if (n === null) return "—";
  const unit = opts.unit ?? "auto";
  const abs = Math.abs(n);
  if (unit === "crore" || (unit === "auto" && abs >= CRORE)) return `₹${indian(n / CRORE, opts.places ?? 2)} cr`;
  if (unit === "lakh" || (unit === "auto" && abs >= LAKH)) return `₹${indian(n / LAKH, opts.places ?? 2)} lakh`;
  const places = opts.places ?? (Number.isInteger(n) ? 0 : 2);
  return `₹${indian(n, places)}`;
}

export function crore(value: unknown, places = 2) {
  return money(value, { unit: "crore", places });
}

export function shares(value: unknown) {
  const n = toNumber(value);
  return n === null ? "—" : `${indian(n, 0)}`;
}

export function pct(value: unknown, places = 2) {
  const n = toNumber(value);
  return n === null ? "—" : `${indian(n, places)}%`;
}

export function multiple(value: unknown, places = 2) {
  const n = toNumber(value);
  return n === null ? "—" : `${indian(n, places)}×`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** 2 Nov 2026, from an ISO date or date-time, read in India Standard Time */
export function day(iso: string | null | undefined): string {
  if (!iso) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    const [y, m, d] = iso.split("-").map(Number);
    return `${d} ${MONTHS[m - 1]} ${y}`;
  }
  const parts = istParts(iso);
  return parts ? `${parts.d} ${MONTHS[parts.m - 1]} ${parts.y}` : iso;
}

/** 17 Dec 2026, 15:28 IST */
export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const p = istParts(iso);
  if (!p) return iso;
  return `${p.d} ${MONTHS[p.m - 1]} ${p.y}, ${p.hh}:${p.mm} IST`;
}

/** 15:28:41 IST */
export function clock(iso: string | null | undefined): string {
  if (!iso) return "—";
  const p = istParts(iso);
  return p ? `${p.hh}:${p.mm}:${p.ss}` : iso;
}

function istParts(iso: string) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  const ist = new Date(t + 5.5 * 3600 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return {
    y: ist.getUTCFullYear(),
    m: ist.getUTCMonth() + 1,
    d: ist.getUTCDate(),
    hh: pad(ist.getUTCHours()),
    mm: pad(ist.getUTCMinutes()),
    ss: pad(ist.getUTCSeconds()),
  };
}

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  return day(iso);
}

export function bytes(n: number | null | undefined) {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function shortHash(h: string | null | undefined, n = 12) {
  return h ? h.slice(0, n) : "—";
}

/** A fact's value in the unit it was read in. */
export function factValue(raw: unknown, unit: string | null | undefined, type?: string | null): string {
  const value = unwrap(raw);
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (type === "date" && typeof value === "string") return day(value);
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) return day(value);
  switch (unit) {
    case "rupee":
      return money(value);
    case "rupee_per_share":
    case "per_share":
      return `₹${indian(value, 2)}`;
    case "shares":
      return `${shares(value)} sh`;
    case "percent":
      return pct(value);
    case "multiple":
      return multiple(value);
    case "count":
      return indian(value, 0);
    default: {
      const n = typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value) ? toNumber(value) : null;
      if (n !== null) return indian(n, Number.isInteger(n) ? 0 : 2);
      return String(value);
    }
  }
}

/** A calculated metric's value in its unit. */
export function metricValue(value: string | null, unit: string): string {
  if (value === null) return "—";
  switch (unit) {
    case "rupee":
      return money(value);
    case "rupee_per_share":
      return `₹${indian(value, 2)}`;
    case "shares":
      return `${shares(value)} sh`;
    case "percent":
      return pct(value);
    case "fraction":
      return pct((toNumber(value) ?? 0) * 100);
    case "multiple":
    case "times":
      return multiple(value);
    case "years":
      return `${indian(value, 0)} years`;
    case "days":
      return `${indian(value, 0)} days`;
    case "count":
      return indian(value, 0);
    case "lakh":
      return `₹${indian(value, 2)} lakh`;
    case "crore":
      return `₹${indian(value, 2)} cr`;
    default:
      return `${indian(value, 2)}${unit && unit !== "none" ? ` ${unit}` : ""}`;
  }
}

export function plural(n: number, one: string, many = `${one}s`) {
  return `${indian(n)} ${n === 1 ? one : many}`;
}
