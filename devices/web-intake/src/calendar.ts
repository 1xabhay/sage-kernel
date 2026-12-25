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

// The BY* parts each FREQ may use: what Google, Apple and Outlook write, minus BYSETPOS. ical.js loops inside
// next() on a rule that never matches (DAILY;BYMONTH=2;BYMONTHDAY=30 ran 62 s), where the step budget below
// cannot see it, so any other shape fails closed before the iterator runs. ponytail: BYSETPOS (Outlook's
// "last weekday") is refused; allow it with a bound if F4b shows a real feed uses it.
const PARTS: Record<string, string[]> = {
  DAILY: ["BYDAY"],
  WEEKLY: ["BYDAY"],
  MONTHLY: ["BYDAY", "BYMONTHDAY"],
  YEARLY: ["BYMONTH", "BYMONTHDAY", "BYDAY"],
};
const MONTH_DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
// The longest INTERVAL each FREQ may use. ical.js walks DAILY and WEEKLY rules day by day, so their INTERVAL
// costs days the step budget does not see: DAILY;INTERVAL=1000;BYDAY=MO took 0.9 s for 1,000 steps, and
// DAILY 31 or WEEKLY 52 about 60 ms, inside the 67 us a step measured below.
const MAX_INTERVAL: Record<string, number> = { DAILY: 31, WEEKLY: 52, MONTHLY: 1000, YEARLY: 1000 };

function checkRule(ve: ICAL.Component): void {
  const rules = ve.getAllProperties("rrule");
  if (rules.length > 1) throw 0;
  if (!rules.length) return;
  const r = rules[0].getFirstValue() as ICAL.Recur;
  const parts = r.parts as Record<string, (string | number)[]>;
  const allowed = PARTS[r.freq];
  if (!allowed || !(r.interval >= 1 && r.interval <= MAX_INTERVAL[r.freq])) throw 0;
  if (Object.keys(parts).some((k) => !allowed.includes(k))) throw 0;
  // BYDAY: a plain weekday in DAILY and WEEKLY, an ordinal up to 5 in MONTHLY and YEARLY.
  const ordinal = r.freq === "MONTHLY" || r.freq === "YEARLY" ? /^[+-]?[1-5]?(MO|TU|WE|TH|FR|SA|SU)$/ : /^(MO|TU|WE|TH|FR|SA|SU)$/;
  if ((parts.BYDAY ?? []).some((d) => !ordinal.test(String(d)))) throw 0;
  // A long INTERVAL with BY* parts can step past every match forever: DAILY every 7th day stays on one
  // weekday, MONTHLY every 12th month on one month, YEARLY every 2nd year off leap years. ical.js then never
  // returns (MONTHLY;INTERVAL=336;BYDAY=-5SA hung; DAILY;INTERVAL=7;BYDAY=FR ran out of memory).
  const by = Object.keys(parts).length > 0;
  if (by && r.freq === "DAILY" && r.interval % 7 === 0) throw 0;
  if (by && r.freq === "MONTHLY" && r.interval > 11) throw 0;
  if (by && r.freq === "YEARLY" && r.interval > 1) throw 0;
  // BYMONTH with BYMONTHDAY: at least one pair must be a real date (not 30 February).
  const days = (parts.BYMONTHDAY ?? []).map((d) => Math.abs(Number(d)));
  if (days.some((d) => !(d >= 1 && d <= 31))) throw 0;
  const months = (parts.BYMONTH ?? []).map(Number);
  if (months.some((m) => !(m >= 1 && m <= 12))) throw 0;
  if (days.length && months.length && !months.some((m) => days.some((d) => d <= MONTH_DAYS[m - 1]))) throw 0;
  // An ordinal weekday with a day of the month (the 5th Monday on the 1st) may never fall: plain weekdays only.
  if (days.length && (parts.BYDAY ?? []).some((d) => /\d/.test(String(d)))) throw 0;
  // YEARLY with a day of the month needs its month, and no weekday (ical.js ran 0.48 s on YEARLY;BYDAY=MO;BYMONTHDAY=-1).
  if (r.freq === "YEARLY" && days.length && (!months.length || parts.BYDAY)) throw 0;
}

// A rule with no COUNT repeats the same way from any start a whole number of intervals later. So DTSTART moves
// forward to about one interval before the window, and DTEND keeps its distance: a daily event from 1973 then
// takes about 20 steps, not 19,700. EXDATE and UNTIL are absolute times and do not move. A monthly start after
// the 28th, or a yearly start on 29 February, moves only by 4 years at a time, so it stays a real date.
function skipAhead(ve: ICAL.Component, from: number): void {
  const r = ve.getFirstPropertyValue("rrule") as ICAL.Recur | null;
  const start = ve.getFirstPropertyValue("dtstart") as ICAL.Time | null;
  if (!r || r.count || !start) return;
  const odd = r.freq === "MONTHLY" ? start.day > 28 : r.freq === "YEARLY" && start.month === 2 && start.day === 29;
  const months = { MONTHLY: 1, YEARLY: 12 }[r.freq as "MONTHLY"] ?? 0; // 0: DAILY, WEEKLY move in days
  const step = r.interval * (odd ? (months === 1 ? 48 : 4) : 1); // in the rule's own unit
  const unit = months ? months * 31 : r.freq === "WEEKLY" ? 7 : 1; // days, at most
  // Wall clock read as UTC is within a day of the real instant; 8 days of margin covers that and one week.
  const k = Math.floor((Math.floor((from - start.toUnixTime() * 1000) / DAY) - 8) / (unit * step));
  if (k <= 0) return;
  const end = ve.getFirstPropertyValue("dtend") as ICAL.Time | null;
  const length = end?.subtractDate(start);
  const t = start.clone();
  if (!months) t.adjust(k * step * unit, 0, 0, 0);
  else {
    const m = t.month - 1 + k * step * months;
    t.year += Math.floor(m / 12);
    t.month = (m % 12) + 1;
  }
  ve.getFirstProperty("dtstart")!.setValue(t);
  if (end && length) {
    const e = t.clone();
    e.addDuration(length);
    ve.getFirstProperty("dtend")!.setValue(e);
  }
}

// An event that ended before the window: a one-off whose end is past, or a rule whose UNTIL is past. Checked
// before ical.js builds the event, so old history costs almost nothing and spends no steps.
function ended(ve: ICAL.Component, from: number): boolean {
  const r = ve.getFirstPropertyValue("rrule") as ICAL.Recur | null;
  const last = (r ? r.until : (ve.getFirstPropertyValue("dtend") ?? ve.getFirstPropertyValue("dtstart"))) as ICAL.Time | null;
  return !!last && last.toUnixTime() * 1000 < from - 2 * DAY;
}

// The feed budget, measured on the Mac (M2 Pro, node 25, the V8 that workerd runs) on the worst feed these
// limits let through: a 1 MB file with 1,000 steps of the costliest rule found by fuzzing
// (MONTHLY;BYDAY=-1TU,2WE,1SU with COUNT, about 67 us a step), filled with past events. 147-156 ms CPU warm
// (median of 9, 5 runs); the first call in a fresh process, which also compiles ical.js, took 228-245 ms.
// The old limits (5 MB, 200,000 steps) cost 1.3 s on 200,000 daily steps, and about 2 minutes on 5 MB of
// one-off events (the exceptions scan above). Real feeds: F4b checks the owner's against 200 ms.
const MAX_CHARS = 1_000_000;
const STEPS_PER_EVENT = 1_000; // a rule with COUNT cannot skip ahead: up to 1,000 times before the window
const STEPS_PER_FEED = 1_000;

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
    checkRule(ve);
    if (ended(ve, from)) continue;
    skipAhead(ve, from);
    // Each EXDATE value costs one step of the event's and the feed's budget: ical.js reads and sorts them all
    // when it builds the iterator, so 10,000 of them must fail closed before that.
    let steps = ve.getAllProperties("exdate").reduce((n, p) => n + p.getValues().length, 0);
    feed += steps;
    if (steps > STEPS_PER_EVENT || feed > STEPS_PER_FEED) throw 0;
    // No exceptions to link (RECURRENCE-ID is dropped above). Without this list, ical.js scans every VEVENT of
    // the file for each event: quadratic, about 4 s for a 1 MB file.
    const ev = new ICAL.Event(ve, { exceptions: [] });
    const tzid = (ve.getFirstProperty("dtstart")?.getParameter("tzid") as string | undefined) ?? null;
    const it = ev.iterator();
    // ponytail: RECURRENCE-ID overrides and DURATION are not kept (plan C9 list). Add if F4b shows moved instances.
    const len = ev.duration.toSeconds() * 1000;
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
