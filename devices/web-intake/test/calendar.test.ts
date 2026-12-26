import { describe, expect, it } from "vitest";
import { freeSlots, hours, type Hours } from "../src/calendar";

const tz = "America/New_York";
const weekdays: Hours = { start: "09:00", end: "17:00", days: [1, 2, 3, 4, 5] };
const mondays: Hours = { ...weekdays, days: [1] };

// Local wall clock in the owner's zone, e.g. "2027-01-04 09:00-17:00".
const fmt = new Intl.DateTimeFormat("sv-SE", {
  timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const local = (s: { start: number; end: number }) =>
  `${fmt.format(s.start)}-${fmt.format(s.end).slice(11)}`;

// Midnight in New York on a date (EST in January).
const nyMidnight = (date: string, offset = "-05:00") => Date.parse(`${date}T00:00:00${offset}`);
const run = (from: number, days: number, hours = weekdays, max?: number) =>
  freeSlots([], { from, days, tz, hours, minutes: 30, max }).map(local);

describe("freeSlots()", () => {
  it("gives the Hours of each working day", () => {
    expect(run(nyMidnight("2027-01-08"), 4)).toEqual(["2027-01-08 09:00-17:00", "2027-01-11 09:00-17:00"]);
  });

  it("keeps wall clock across the 2027-03-14 DST change", () => {
    expect(run(nyMidnight("2027-03-08"), 8, mondays)).toEqual(["2027-03-08 09:00-17:00", "2027-03-15 09:00-17:00"]);
  });

  it("starts no earlier than now", () => {
    expect(run(nyMidnight("2027-01-04") + 13 * 3_600_000, 1)).toEqual(["2027-01-04 13:00-17:00"]);
  });

  it("a short busy time inside a long one does not open a gap", () => {
    const at = (h: number) => nyMidnight("2027-01-04") + h * 3_600_000;
    const b = [{ start: at(9), end: at(13) }, { start: at(10), end: at(11) }];
    const out = freeSlots(b, { from: at(0), days: 1, tz, hours: weekdays, minutes: 30 }).map(local);
    expect(out).toEqual(["2027-01-04 13:00-17:00"]);
  });

  it("max caps the list", () => {
    expect(run(nyMidnight("2027-01-04"), 5, weekdays, 3)).toHaveLength(3);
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
