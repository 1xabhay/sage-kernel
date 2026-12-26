// The owner's working hours (about.md "Hours:" line) -> free slots -> one line for the draft prompt.
// No calendar is read here: the owner's calendar stays home (call screening, 2026-12-26).

export type Interval = { start: number; end: number }; // epoch ms
export type Hours = { start: string; end: string; days: number[] }; // "09:00", 0=Sun


// Offset of tz at an instant, in ms (local - UTC).
const fmts = new Map<string, Intl.DateTimeFormat>(); // building a formatter is slow; one per zone
function offset(at: number, tz: string): number {
  let f = fmts.get(tz);
  if (!f) fmts.set(tz, (f = new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric",
    hour: "numeric", minute: "numeric", second: "numeric",
  })));
  const p = Object.fromEntries(f.formatToParts(at).map((x) => [x.type, +x.value]));
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - Math.floor(at / 1000) * 1000;
}

// Wall clock in tz -> epoch ms. Two passes settle the DST edge.
function zoned(y: number, mo: number, d: number, h: number, mi: number, tz: string): number {
  const guess = Date.UTC(y, mo - 1, d, h, mi);
  const t = guess - offset(guess, tz);
  return guess - offset(t, tz);
}

export function freeSlots(
  busy: Interval[],
  o: { from: number; days: number; tz: string; hours: Hours; minutes: number; max?: number },
): Interval[] {
  const [sh, sm] = o.hours.start.split(":").map(Number);
  const [eh, em] = o.hours.end.split(":").map(Number);
  const min = o.minutes * 60_000, out: Interval[] = [];
  const local = new Date(o.from + offset(o.from, o.tz)); // wall clock of `from`, read with UTC getters
  for (let i = 0; i < o.days; i++) {
    const d = new Date(Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate() + i));
    if (!o.hours.days.includes(d.getUTCDay())) continue;
    const [y, mo, dd] = [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
    let cur = Math.max(o.from, zoned(y, mo, dd, sh, sm, o.tz));
    const end = zoned(y, mo, dd, eh, em, o.tz);
    for (const b of busy) {
      if (b.end <= cur || b.start >= end) continue;
      if (b.start - cur >= min) out.push({ start: cur, end: b.start });
      cur = b.end;
    }
    if (end - cur >= min) out.push({ start: cur, end });
  }
  return out.slice(0, o.max ?? Infinity);
}

const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

// The "Hours:" line of the public about.md, e.g. "Hours: Mon-Fri 09:00-17:00 America/New_York".
// Null when the line is missing or wrong: then the draft offers no times.
export function hours(about: string): { tz: string; hours: Hours } | null {
  const m = about.match(/^hours:\s*(.+?)\s+(\d\d:\d\d)-(\d\d:\d\d)\s+(\S+)\s*$/im);
  if (!m) return null;
  const days: number[] = [];
  for (const part of m[1].toLowerCase().split(",")) {
    const [a, b = a] = part.trim().split("-").map((d) => DAYS.indexOf(d.slice(0, 3)));
    if (a < 0 || b < 0) return null;
    for (let d = a; ; d = (d + 1) % 7) {
      days.push(d);
      if (d === b) break;
    }
  }
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: m[4] });
  } catch {
    return null;
  }
  return { tz: m[4], hours: { start: m[2], end: m[3], days } };
}

// The only time text the draft model sees.
export function promptLine(slots: Interval[], tz: string): string {
  if (!slots.length) return "";
  const day = new Intl.DateTimeFormat("en-GB", { timeZone: tz, weekday: "short", day: "numeric", month: "short" });
  const hm = new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const lines = slots.map((s) => `- ${day.format(s.start)}, ${hm.format(s.start)}-${hm.format(s.end)}`);
  return [`The owner is free at these times (${tz}):`, ...lines].join("\n");
}
