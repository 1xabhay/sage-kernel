// The real-model evals share the live Worker's Workers AI free quota (10,000 neurons a UTC day). A run that
// used it all once left the live intake on its no-model defaults. The guard: a per-run budget at 40 % of the
// day, a stop at the first 429, and one run a day. Pure code here, no model and no network.
import { describe, expect, it } from "vitest";
import { DAILY_NEURONS, NEURONS, RUN_SHARE, budget, claimRun } from "../test-real/budget";

const BIG = "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
const SMALL = "@cf/meta/llama-3.1-8b-instruct-fp8-fast";
const env = { CF_AI_TOKEN: "t", CF_ACCOUNT_ID: "a" };
const ok = async () => Response.json({ result: { response: { urgency: "normal" } } });

describe("the eval budget", () => {
  it("is 40 % of the day: 20 neurons a 70B call, 5 an 8B call", () => {
    expect(DAILY_NEURONS * RUN_SHARE).toBe(4000);
    expect(NEURONS[BIG]).toBe(20);
    expect(NEURONS[SMALL]).toBe(5);
  });

  it("stops after the budget, sends nothing more, and fails the run with 'eval budget reached'", async () => {
    let sent = 0;
    const b = budget(60);
    const real = b.rest(env, BIG, async () => (sent++, ok()));
    for (let i = 0; i < 3; i++) await real([]);
    await expect(real([])).rejects.toThrow("eval budget reached");
    await expect(b.rest(env, SMALL, ok)([])).rejects.toThrow("eval budget reached"); // sticky
    expect(sent).toBe(3);
    expect(b.used()).toBe(60);
    expect(() => b.check()).toThrow("eval budget reached");
  });

  it("stops at the first 429, with no retry, and every later call is refused unsent", async () => {
    let sent = 0;
    const b = budget();
    const real = b.rest(env, BIG, async () => (sent++, new Response("{}", { status: 429 })));
    await expect(real([])).rejects.toThrow(/eval budget reached.*429/);
    await expect(real([])).rejects.toThrow("eval budget reached");
    expect(sent).toBe(1);
    expect(() => b.check()).toThrow(/429/);
  });

  it("an unknown model is priced as the 70B one", async () => {
    const b = budget();
    await b.rest(env, "@cf/x/unknown", ok)([]);
    expect(b.used()).toBe(20);
  });

  it("afford refuses a planned run over the budget before any call", () => {
    const b = budget(100);
    expect(() => b.afford(BIG, 5)).not.toThrow();
    expect(() => b.afford(BIG, 6)).toThrow("eval budget reached");
  });

  it("gives the model's answer back as text, and a run under budget checks clean", async () => {
    const b = budget();
    expect(await b.rest(env, BIG, ok)([])).toBe('{"urgency":"normal"}');
    expect(() => b.check()).not.toThrow();
  });
});

describe("one real eval run a UTC day", () => {
  const at = new Date("2026-12-27T01:00:00Z");

  it("the first run of the day is recorded", () => {
    const log = JSON.parse(claimRun(undefined, { at, pid: 1, args: "phishing", force: false }));
    expect(log).toEqual([{ at: at.toISOString(), pid: 1, args: "phishing", forced: false }]);
  });

  it("a second run that day is refused unless EVAL_FORCE=1", () => {
    const first = claimRun(undefined, { at, pid: 1, args: "phishing", force: false });
    expect(() => claimRun(first, { at, pid: 2, args: "spam", force: false })).toThrow(/already ran.*EVAL_FORCE=1/);
    expect(JSON.parse(claimRun(first, { at, pid: 2, args: "spam", force: true }))).toHaveLength(2);
  });

  it("the same process loading the config twice is the same run", () => {
    const first = claimRun(undefined, { at, pid: 1, args: "phishing", force: false });
    expect(claimRun(first, { at, pid: 1, args: "phishing", force: false })).toBe(first);
  });
});
