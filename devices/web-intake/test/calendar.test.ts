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

  it("a SECONDLY RRULE runs out of steps and is refused", () => {
    const e = fails(event("DTSTART:20270104T100000Z\r\nDTEND:20270104T100001Z\r\nRRULE:FREQ=SECONDLY"));
    expect(e.message).toBe("invalid calendar");
  });

  it("an RRULE that needs too many steps to reach the window is refused", () => {
    const e = fails(event("DTSTART:19000101T100000Z\r\nDTEND:19000101T110000Z\r\nRRULE:FREQ=DAILY"));
    expect(e.message).toBe("invalid calendar");
  });

  it("a feed whose events together need too many steps is refused", () => {
    // 11 daily events from 1973: each is under the per-event budget, together they are over the feed budget.
    const one = (i: number) =>
      `BEGIN:VEVENT\r\nUID:f${i}@l2\r\nDTSTART:19730101T100000Z\r\nDTEND:19730101T110000Z\r\nRRULE:FREQ=DAILY\r\nEND:VEVENT\r\n`;
    const feed = (n: number) => `BEGIN:VCALENDAR\r\nVERSION:2.0\r\n${Array.from({ length: n }, (_, i) => one(i)).join("")}END:VCALENDAR\r\n`;
    expect(busy(feed(1), from, from + DAY14, tz)).toHaveLength(14); // one alone is fine
    const ics = feed(11);
    expect(fails(ics).message).toBe("invalid calendar");
  });

  it("a feed over 5 MB is refused", () => {
    expect(fails(event("DTSTART:20270104T100000Z").padEnd(5_000_001, " ")).message).toBe("invalid calendar");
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
