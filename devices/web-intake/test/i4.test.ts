// I4: the model prompt holds no calendar text, and at most 3 slots. The ICS goes in through the DO alarm,
// as in production; the text the model would see comes out of Intake.calendar().
import { env } from "cloudflare:workers";
import { runDurableObjectAlarm, runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import secret from "./fixtures/secret-weekly.ics?raw";

const about = "# About\nHours: Mon-Fri 09:00-17:00 America/New_York\n";
const TEXT = /Secret|oncology|Room 4|clinic|private notes|scan|SUMMARY|LOCATION|DESCRIPTION/i;

afterEach(() => vi.restoreAllMocks());

describe("I4: no calendar text reaches the model", () => {
  it("the prompt line and the DO cache hold times only, at most 3 slots", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(secret));
    const stub = env.INTAKE.get(env.INTAKE.idFromName("i4"));

    expect(await stub.calendar(about)).toBe(""); // no cache yet: no slots, and an alarm is set
    expect(await runDurableObjectAlarm(stub)).toBe(true);
    expect(fetch).toHaveBeenCalledOnce();
    expect(String(fetch.mock.calls[0][0])).toBe(env.SAGE_INTAKE_ICS_URL);

    const line = await stub.calendar(about);
    expect(line).not.toMatch(TEXT);
    const slots = line.split("\n").filter((l) => l.startsWith("- "));
    expect(slots.length).toBeGreaterThan(0);
    expect(slots.length).toBeLessThanOrEqual(3);

    const stored = await runInDurableObject(stub, async (_i, state) => JSON.stringify([...(await state.storage.list())]));
    expect(stored).not.toMatch(TEXT);
    expect(await runInDurableObject(stub, (_i, state) => state.storage.getAlarm())).not.toBeNull(); // refreshes again
  });

  it("a feed that fails to fetch gives no slots and sets the next alarm", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("down", { status: 503 }));
    const stub = env.INTAKE.get(env.INTAKE.idFromName("down"));
    await stub.calendar(about);
    await runDurableObjectAlarm(stub);
    expect(await stub.calendar(about)).toBe("");
    expect(await runInDurableObject(stub, (_i, state) => state.storage.getAlarm())).not.toBeNull();
  });
});
