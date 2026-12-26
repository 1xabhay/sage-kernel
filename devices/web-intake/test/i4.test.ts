// I4: the model prompt holds no calendar text, and at most 3 slots. The ICS goes in through the DO alarm,
// as in production; the text the model would see comes out of Intake.calendar().
import { env } from "cloudflare:workers";
import { runDurableObjectAlarm, runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import secret from "./fixtures/secret-weekly.ics?raw";
import { TRIAGE_LINE } from "../src/triage";
import type { Intake } from "../src/index";
import type { Message } from "../src/model";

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
    // The secret event is busy 10:00-11:00 every weekday: no slot may overlap it. A parser that dropped
    // every event would offer 09:00-17:00 and fail here.
    for (const s of slots) {
      const [, from, to] = s.match(/(\d\d:\d\d)-(\d\d:\d\d)$/)!;
      expect(from < "11:00" && to > "10:00", s).toBe(false);
    }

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

  it("the visitor's model prompt and the draft prompt carry the slots (at most 3), and no event text", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(secret));
    const stub = env.INTAKE.get(env.INTAKE.idFromName("i4-prompt"));
    await stub.calendar(about);
    await runDurableObjectAlarm(stub);
    const seen: Message[][] = [];
    await runInDurableObject(stub, async (o: Intake, state) => {
      o.about = about;
      o.complete = async (m) => (seen.push(m), 'Noted.\nASK {"from":"Ann","want":"a call","urgency":"normal"}');
      const sid = o.openSession("ip-i4", Date.now())!;
      await o.chat(sid, "When is the owner free?", Date.now(), "https://intake.example");
      const id = String(state.storage.sql.exec("SELECT id FROM asks").one().id);
      await o.ensureDraft(id);
    });
    expect(seen).toHaveLength(3); // one chat turn, its urgency triage, one draft
    expect(JSON.stringify(seen)).not.toMatch(TEXT);
    for (const m of seen.filter((x) => !x[0].content.startsWith(TRIAGE_LINE))) {
      const system = m[0].content;
      expect(system).toContain("The owner is free at these times (America/New_York):");
      const slots = system.split("\n").filter((l) => /^- \w{3} \d/.test(l));
      expect(slots.length).toBeGreaterThan(0);
      expect(slots.length).toBeLessThanOrEqual(3);
      expect(JSON.stringify(m)).not.toMatch(TEXT);
    }
  });
});

// Plan follow-ups (2nd and 3rd review of index.ts): the busy cache fails closed. Sage offers no times from a
// cache it cannot trust: one the calendar host refused, one too old, one whose window has run out, or one
// that was being replaced when the parse was cut short.
describe("the busy cache fails closed", () => {
  const REFRESH = 30 * 60_000;
  type Cache = { busy: unknown[]; fetchedAt: number; to: number };
  let n = 0;
  // A fresh object with a good cache: one alarm on the secret fixture, and slots on offer.
  async function cached() {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(secret));
    const stub = env.INTAKE.get(env.INTAKE.idFromName(`cache-${++n}`));
    await stub.calendar(about);
    await runDurableObjectAlarm(stub);
    expect(await stub.calendar(about)).toContain("The owner is free");
    return stub; // fetch stays mocked: a later alarm never reaches the network

  }
  const edit = (stub: DurableObjectStub<Intake>, f: (c: Cache) => Cache) =>
    runInDurableObject(stub, async (_i, state) => {
      const c = await state.storage.get<Cache>("cal");
      expect(c && Object.keys(c).sort()).toEqual(["busy", "fetchedAt", "to"]);
      await state.storage.put("cal", f(c!));
    });

  for (const status of [401, 403, 404, 410])
    it(`a ${status} from the calendar host drops the cache: no slots`, async () => {
      const stub = await cached();
      vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("gone", { status }));
      await runDurableObjectAlarm(stub);
      expect(await stub.calendar(about)).toBe("");
    });

  it("a 503 or a network error keeps a fresh cache; older than 3 refresh periods it gives no slots", async () => {
    const stub = await cached();
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("busy", { status: 503 }));
    await runDurableObjectAlarm(stub);
    expect(await stub.calendar(about)).toContain("The owner is free");
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("network"));
    await runDurableObjectAlarm(stub);
    expect(await stub.calendar(about)).toContain("The owner is free");
    await edit(stub, (c) => ({ ...c, fetchedAt: Date.now() - 3 * REFRESH - 1000 }));
    expect(await stub.calendar(about)).toBe("");
  });

  it("a cache whose window has run out gives no slots", async () => {
    const stub = await cached();
    await edit(stub, (c) => ({ ...c, to: Date.now() - 1 }));
    expect(await stub.calendar(about)).toBe("");
  });

  it("with the ICS URL unset, the alarm drops the cache", async () => {
    const stub = await cached();
    await runInDurableObject(stub, (o: Intake) => {
      o.icsUrl = "";
    });
    await runDurableObjectAlarm(stub);
    expect(await stub.calendar(about)).toBe("");
  });

  it("the alarm drops the old cache before it reads and parses the new file", async () => {
    // A CPU kill mid-parse never reaches a catch block. So the old cache must already be gone while the new
    // file is read, or the kill would leave it in place (fail open).
    const stub = await cached();
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(new ReadableStream({
        async start(c) {
          c.enqueue(new TextEncoder().encode(secret.slice(0, 50)));
          await held;
          c.enqueue(new TextEncoder().encode(secret.slice(50)));
          c.close();
        },
      })),
    );
    const alarm = runDurableObjectAlarm(stub);
    await new Promise((r) => setTimeout(r, 50));
    expect(await stub.calendar(about)).toBe(""); // mid-read: the old cache is gone
    release();
    await alarm;
    expect(await stub.calendar(about)).toContain("The owner is free");
  });
});
