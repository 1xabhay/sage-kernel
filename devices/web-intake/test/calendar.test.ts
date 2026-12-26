import { describe, expect, it } from "vitest";
import { busy, freeSlots, hours, stripped, type Hours } from "../src/calendar";
import empty from "./fixtures/empty.ics?raw";
import weekly from "./fixtures/weekly-exdate.ics?raw";
import allDay from "./fixtures/all-day.ics?raw";
import tzid from "./fixtures/tzid.ics?raw";
import dst from "./fixtures/dst.ics?raw";
import midnight from "./fixtures/midnight.ics?raw";
import b2b from "./fixtures/back-to-back.ics?raw";

const tz = "America/New_York";
const weekdays: Hours = { start: "09:00", end: "17:00", days: [1, 2, 3, 4, 5] };
const mondays: Hours = { ...weekdays, days: [1] };

// Local wall clock in the owner's zone, e.g. "2027-01-04 09:00-17:00".
const fmt = new Intl.DateTimeFormat("sv-SE", {
  timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const local = (s: { start: number; end: number }) =>
  `${fmt.format(s.start)}-${fmt.format(s.end).slice(11)}`;

// Midnight in New York on a date (EST, all fixtures but dst are in January).
const nyMidnight = (date: string, offset = "-05:00") => Date.parse(`${date}T00:00:00${offset}`);

function run(ics: string, from: number, days: number, hours = weekdays, max?: number) {
  const b = busy(ics, from, from + days * 86_400_000, tz);
  return freeSlots(b, { from, days, tz, hours, minutes: 30, max }).map(local);
}

describe("F4a fixtures", () => {
  it("empty calendar", () => {
    expect(run(empty, nyMidnight("2027-01-04"), 2)).toEqual([
      "2027-01-04 09:00-17:00",
      "2027-01-05 09:00-17:00",
    ]);
  });

  it("weekly RRULE with EXDATE", () => {
    expect(run(weekly, nyMidnight("2027-01-04"), 15, mondays)).toEqual([
      "2027-01-04 09:00-10:00",
      "2027-01-04 11:00-17:00",
      "2027-01-11 09:00-17:00",
      "2027-01-18 09:00-10:00",
      "2027-01-18 11:00-17:00",
    ]);
  });

  it("all-day event blocks the day", () => {
    expect(run(allDay, nyMidnight("2027-01-04"), 3)).toEqual([
      "2027-01-04 09:00-17:00",
      "2027-01-06 09:00-17:00",
    ]);
  });

  it("TZID event in another zone", () => {
    expect(run(tzid, nyMidnight("2027-01-04"), 1)).toEqual(["2027-01-04 10:00-17:00"]);
  });

  it("weekly event keeps wall clock across the 2027-03-14 DST change", () => {
    expect(run(dst, nyMidnight("2027-03-08"), 8, mondays)).toEqual([
      "2027-03-08 09:00-10:00",
      "2027-03-08 11:00-17:00",
      "2027-03-15 09:00-10:00",
      "2027-03-15 11:00-17:00",
    ]);
  });

  it("event across midnight", () => {
    expect(run(midnight, nyMidnight("2027-01-05"), 2)).toEqual([
      "2027-01-05 09:00-17:00",
      "2027-01-06 10:00-17:00",
    ]);
  });

  it("back-to-back events leave no gap; short gaps are dropped", () => {
    expect(run(b2b, nyMidnight("2027-01-04"), 1)).toEqual([
      "2027-01-04 09:00-09:30",
      "2027-01-04 12:00-17:00",
    ]);
  });
});

describe("extra checks", () => {
  it("a short event inside a long one does not open a gap", () => {
    const at = (h: number) => nyMidnight("2027-01-04") + h * 3_600_000;
    const b = [{ start: at(9), end: at(13) }, { start: at(10), end: at(11) }];
    const out = freeSlots(b, { from: at(0), days: 1, tz, hours: weekdays, minutes: 30 }).map(local);
    expect(out).toEqual(["2027-01-04 13:00-17:00"]);
  });

  it("max caps the list", () => {
    expect(run(empty, nyMidnight("2027-01-04"), 5, weekdays, 3)).toHaveLength(3);
  });

  it("stripped() keeps only DTSTART, DTEND, RRULE, EXDATE", () => {
    const names = stripped(weekly).flatMap((ve) => ve.getAllProperties().map((p) => p.name));
    expect(names.sort()).toEqual(["dtend", "dtstart", "exdate", "rrule"]);
  });

  it("busy() output holds no event text", () => {
    const out = JSON.stringify(busy(weekly, nyMidnight("2027-01-04"), nyMidnight("2027-01-20"), tz));
    expect(out).not.toMatch(/Secret|oncology|Room|private/);
  });
});

// Plan follow-ups from the security review of slots.ts: hostile or broken feeds fail closed, with no calendar text.
describe("hostile feeds", () => {
  const event = (lines: string) =>
    `BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:h@l2\r\n${lines}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n`;
  const from = nyMidnight("2027-01-04");
  const DAY14 = 14 * 86_400_000;
  const fails = (ics: string) => {
    try {
      busy(ics, from, from + 14 * 86_400_000, tz);
    } catch (e) {
      return e as Error;
    }
    throw new Error("busy() did not throw");
  };

  it("a SECONDLY RRULE is refused", () => {
    const e = fails(event("DTSTART:20270104T100000Z\r\nDTEND:20270104T100001Z\r\nRRULE:FREQ=SECONDLY"));
    expect(e.message).toBe("invalid calendar");
  });

  it("a rule with COUNT that needs too many steps to reach the window is refused", () => {
    const e = fails(event("DTSTART:19000101T100000Z\r\nDTEND:19000101T110000Z\r\nRRULE:FREQ=DAILY;COUNT=100000"));
    expect(e.message).toBe("invalid calendar");
  });

  it("a rule with no COUNT skips ahead to the window: a daily event from 1900 reads", () => {
    const ics = event("DTSTART:19000101T100000Z\r\nDTEND:19000101T110000Z\r\nRRULE:FREQ=DAILY");
    const out = busy(ics, from, from + DAY14, tz);
    expect(out).toHaveLength(14);
    expect(new Date(out[0].start).toISOString()).toBe("2027-01-04T10:00:00.000Z");
  });

  it("a feed whose events together need too many steps is refused", () => {
    // COUNT rules cannot skip ahead. 600 steps each: one is under the per-event budget, two are over the feed budget.
    const one = (i: number) =>
      `BEGIN:VEVENT\r\nUID:f${i}@l2\r\nDTSTART:20250101T100000Z\r\nDTEND:20250101T110000Z\r\nRRULE:FREQ=DAILY;COUNT=600\r\nEND:VEVENT\r\n`;
    const feed = (n: number) => `BEGIN:VCALENDAR\r\nVERSION:2.0\r\n${Array.from({ length: n }, (_, i) => one(i)).join("")}END:VCALENDAR\r\n`;
    expect(busy(feed(1), from, from + DAY14, tz)).toHaveLength(0); // one alone is fine (it ended in 2026)
    expect(fails(feed(2)).message).toBe("invalid calendar");
  });

  it("a feed over 1 MB is refused", () => {
    expect(fails(event("DTSTART:20270104T100000Z").padEnd(1_000_001, " ")).message).toBe("invalid calendar");
  });

  // The step budget counts only the times ical.js yields. A rule it must loop on inside next() burns CPU
  // the budget never sees, so the rule's shape is checked before the iterator runs.
  const rule = (r: string) => event(`DTSTART:20270104T100000Z\r\nDTEND:20270104T110000Z\r\nRRULE:${r}`);

  it("a sub-daily FREQ is refused, even one that fits the step budget", () => {
    for (const f of ["SECONDLY", "MINUTELY", "HOURLY"]) expect(fails(rule(`FREQ=${f};COUNT=3`)).message).toBe("invalid calendar");
  });

  it("an INTERVAL over 1000 is refused", () => {
    expect(busy(rule("FREQ=YEARLY;INTERVAL=1000"), from, from + DAY14, tz)).toHaveLength(1);
    expect(fails(rule("FREQ=YEARLY;INTERVAL=1001")).message).toBe("invalid calendar");
  });

  // Plan follow-up (review of calendar.ts): ical.js walks DAILY and WEEKLY rules day by day, so a long INTERVAL
  // costs days, not steps (DAILY;INTERVAL=1000;BYDAY=MO took 0.9 s for 1,000 steps). DAILY <= 31, WEEKLY <= 52.
  it("a DAILY INTERVAL over 31 or a WEEKLY INTERVAL over 52 is refused; up to them reads", () => {
    for (const r of ["FREQ=DAILY;INTERVAL=1000", "FREQ=DAILY;INTERVAL=32", "FREQ=WEEKLY;INTERVAL=53", "FREQ=DAILY;INTERVAL=1000;COUNT=5"])
      expect(fails(rule(r)).message, r).toBe("invalid calendar");
    for (const r of ["FREQ=DAILY;INTERVAL=31", "FREQ=WEEKLY;INTERVAL=52;BYDAY=MO", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH", "FREQ=MONTHLY;INTERVAL=3"])
      expect(busy(rule(r), from, from + DAY14, tz), r).not.toHaveLength(0);
  });

  it("a VEVENT with two RRULEs is refused", () => {
    expect(fails(rule("FREQ=WEEKLY\r\nRRULE:FREQ=DAILY")).message).toBe("invalid calendar");
  });

  it("an impossible BY* rule is refused at once, before ical.js loops on it", () => {
    // Measured on the old code: DAILY;BYMONTH=2;BYMONTHDAY=30 ran 62 s, DAILY;BYDAY=1MO 66 s,
    // YEARLY;BYMONTH=4;BYMONTHDAY=31;BYDAY=MO 0.46 s, MONTHLY;BYDAY=MO;BYSETPOS=6 45 ms per event.
    const t = performance.now();
    for (const r of [
      "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30",
      "FREQ=DAILY;BYDAY=1MO",
      "FREQ=YEARLY;BYMONTH=4;BYMONTHDAY=31;BYDAY=MO",
      "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=6",
      "FREQ=WEEKLY;BYMONTHDAY=3",
      "FREQ=YEARLY;BYDAY=53MO",
    ])
      expect(fails(rule(r)).message, r).toBe("invalid calendar");
    expect(performance.now() - t).toBeLessThan(100);
  });

  // Verify round 2: removing the real-date check left every test green. These rules may never fall.
  it("a yearly rule on a date that does not exist (30 February, 31 April) is refused", () => {
    for (const r of ["FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "FREQ=YEARLY;BYMONTH=4;BYMONTHDAY=31"])
      expect(fails(rule(r)).message, r).toBe("invalid calendar");
  });

  // Plan follow-up (review of calendar.ts): EXDATE values were not charged to the budget. Each one now costs
  // a step of the event's and the feed's budget, so 10,000 of them fail closed before ical.js expands them.
  // Dates after the window, so they exclude nothing the test reads.
  const stamps = (n: number, from = Date.UTC(2028, 0, 1, 10)) =>
    Array.from({ length: n }, (_, i) => new Date(from + i * 86_400_000).toISOString().replace(/[-:]|\.\d+/g, ""));
  const daily = (uid: string, ex: string) =>
    `BEGIN:VEVENT\r\nUID:${uid}@l2\r\nDTSTART:20260101T100000Z\r\nDTEND:20260101T110000Z\r\nRRULE:FREQ=DAILY\r\n${ex}END:VEVENT\r\n`;
  const cal = (events: string) => `BEGIN:VCALENDAR\r\nVERSION:2.0\r\n${events}END:VCALENDAR\r\n`;

  it("10,000 EXDATEs are refused (fail closed, no slots), in bounded CPU", () => {
    const t = performance.now();
    const oneLine = cal(daily("x1", `EXDATE:${stamps(10_000).join(",")}\r\n`));
    const manyLines = cal(daily("x2", stamps(10_000).map((d) => `EXDATE:${d}\r\n`).join("")));
    for (const ics of [oneLine, manyLines]) expect(fails(ics).message).toBe("invalid calendar");
    expect(performance.now() - t).toBeLessThan(500);
  });

  it("EXDATEs count against the feed budget too", () => {
    // 600 EXDATEs each: one event is under the per-event budget; two together are over the feed budget.
    const ev = (i: number) => daily(`xf${i}`, `EXDATE:${stamps(600).join(",")}\r\n`);
    expect(busy(cal(ev(0)), from, from + DAY14, tz)).toHaveLength(14);
    expect(fails(cal(ev(0) + ev(1))).message).toBe("invalid calendar");
  });

  it("the rules real calendars write still read", () => {
    for (const r of [
      "FREQ=DAILY;INTERVAL=2;COUNT=5",
      "FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR",
      "FREQ=WEEKLY;WKST=MO;BYDAY=MO,WE",
      "FREQ=WEEKLY;UNTIL=20270301T000000Z",
      "FREQ=MONTHLY;BYDAY=-1FR",
      "FREQ=MONTHLY;BYDAY=2TU",
      "FREQ=MONTHLY;BYMONTHDAY=15",
      "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29",
      "FREQ=YEARLY;BYMONTH=1;BYDAY=2MO",
    ])
      expect(() => busy(rule(r), from, from + DAY14, tz), r).not.toThrow();
  });

  it("a 1 MB feed, mostly history, reads in well under a second", () => {
    // ical.js links each event to its exceptions by scanning every VEVENT of the file: quadratic, about 4 s
    // for 1 MB. RECURRENCE-ID is dropped at parse (C9), so there are none to link; and past events are skipped
    // before ical.js builds them.
    const one = (i: number, day: string) =>
      `BEGIN:VEVENT\r\nUID:o${i}@l2\r\nDTSTART:${day}T100000Z\r\nDTEND:${day}T110000Z\r\nEND:VEVENT\r\n`;
    let body = Array.from({ length: 900 }, (_, i) => one(i, "20270105")).join("");
    for (let i = 900; body.length < 999_000; i++) body += one(i, `20${10 + (i % 15)}0105`);
    const ics = `BEGIN:VCALENDAR\r\nVERSION:2.0\r\n${body}END:VCALENDAR\r\n`;
    expect(ics.length).toBeGreaterThan(990_000);
    const t = performance.now();
    expect(busy(ics, from, from + DAY14, tz)).toHaveLength(900);
    expect(performance.now() - t).toBeLessThan(500);
  });

  it("a parse error does not echo the event text", () => {
    const e = fails(event("DTSTART:20270104T100000Z\r\nDESCRIPTION:Secret diagnosis\r\nSecret diagnosis two"));
    expect(e.message).toBe("invalid calendar");
    expect(e.cause).toBeUndefined();
    expect(String(e.stack)).not.toMatch(/Secret/);
  });
});

describe("hours() reads the Hours line of about.md", () => {
  it("reads a day range, the times and the zone", () => {
    expect(hours("# About\nHours: Mon-Fri 09:00-17:00 America/New_York\n")).toEqual({
      tz: "America/New_York",
      hours: { start: "09:00", end: "17:00", days: [1, 2, 3, 4, 5] },
    });
  });

  it("reads a day list", () => {
    expect(hours("hours: Mon, Wed, Sat 10:30-12:00 Europe/London")?.hours.days).toEqual([1, 3, 6]);
  });

  it("gives null with no Hours line or an unknown zone", () => {
    expect(hours("# About\nNo hours here.")).toBeNull();
    expect(hours("Hours: Mon-Fri 09:00-17:00 Mars/Olympus")).toBeNull();
  });
});
