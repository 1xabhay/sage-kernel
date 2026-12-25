// Lane L2 (plan C9, I4): ICS -> busy intervals -> free slots -> one prompt line. Event text never leaves busy().
import ICAL from "ical.js";

export type Interval = { start: number; end: number }; // epoch ms
export type Hours = { start: string; end: string; days: number[] }; // "09:00", 0=Sun

const KEEP = new Set(["dtstart", "dtend", "rrule", "exdate"]); // C9: all else dropped at parse
const DAY = 86_400_000;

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

function epoch(t: ICAL.Time, tzid: string | null, ownerTz: string): number {
  if (t.zone === ICAL.Timezone.utcTimezone) return t.toUnixTime() * 1000;
  // ponytail: IANA TZIDs only (Google, Apple). Windows names (Outlook) throw here; register VTIMEZONEs if F4b hits it.
  return zoned(t.year, t.month, t.day, t.hour, t.minute, tzid ?? ownerTz);
}

// VEVENTs with only the KEEP properties. Copy the list: removeProperty mutates it mid-loop.
export function stripped(ics: string): ICAL.Component[] {
  const ves = new ICAL.Component(ICAL.parse(ics)).getAllSubcomponents("vevent");
  for (const ve of ves) for (const p of [...ve.getAllProperties()]) if (!KEEP.has(p.name)) ve.removeProperty(p);
  return ves;
}

const MAX_CHARS = 5_000_000;
// The step budget bounds the CPU of any RRULE, SECONDLY included: no FREQ list needed.
const STEPS_PER_EVENT = 20_000; // a daily event from about 1972 on; older ones fail closed
const STEPS_PER_FEED = 200_000; // about 1 s of CPU, measured on the Mac

// Any problem, hostile or broken, throws one constant error: no cause, so no calendar text in a log.
export function busy(ics: string, from: number, to: number, tz: string): Interval[] {
  let out: Interval[];
  try {
    out = expand(ics, from, to, tz);
  } catch {
    throw new Error("invalid calendar");
  }
  return out.sort((a, b) => a.start - b.start);
}

function expand(ics: string, from: number, to: number, tz: string): Interval[] {
  if (ics.length > MAX_CHARS) throw 0;
  const out: Interval[] = [];
  let feed = 0;
  for (const ve of stripped(ics)) {
    const ev = new ICAL.Event(ve);
    const tzid = (ve.getFirstProperty("dtstart")?.getParameter("tzid") as string | undefined) ?? null;
    const it = ev.iterator();
    // ponytail: RECURRENCE-ID overrides and DURATION are not kept (plan C9 list). Add if F4b shows moved instances.
    const len = ev.duration.toSeconds() * 1000;
    let steps = 0;
    for (let next = it.next(); next; next = it.next()) {
      if (++steps > STEPS_PER_EVENT || ++feed > STEPS_PER_FEED) throw 0;
      // Cheap skip: wall clock read as UTC is within 1 day of the real instant.
      if (next.toUnixTime() * 1000 + len < from - DAY) continue;
      const { startDate, endDate } = ev.getOccurrenceDetails(next);
      const s = epoch(startDate, tzid, tz), e = epoch(endDate, tzid, tz);
      if (s >= to) break;
      if (e > from) out.push({ start: s, end: e });
      if (!ev.isRecurring()) break;
    }
  }
  return out;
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
// Null when the line is missing or wrong: then Sage offers no times.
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

// The only calendar text the model sees: times, nothing from the events.
export function promptLine(slots: Interval[], tz: string): string {
  if (!slots.length) return "";
  const day = new Intl.DateTimeFormat("en-GB", { timeZone: tz, weekday: "short", day: "numeric", month: "short" });
  const hm = new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const lines = slots.map((s) => `- ${day.format(s.start)}, ${hm.format(s.start)}-${hm.format(s.end)}`);
  return [`The owner is free at these times (${tz}):`, ...lines].join("\n");
}
