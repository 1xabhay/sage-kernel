// The eval cap. The real-model evals share the live Worker's Workers AI free quota: once it is used up, the
// live intake falls back to its no-model defaults until 00:00 UTC (a round-2 eval did that, 2026-12-26).
// So: one run a UTC day (claimRun, checked in vitest.real.config.ts), each run at most 40 % of the day
// (budget), and a stop at the first 429. Unit tests: test/eval-budget.test.ts.
import { type Complete, responseText } from "../src/model";

export const DAILY_NEURONS = 10_000; // the free tier, per UTC day, for the whole account
export const RUN_SHARE = 0.4; // what one eval run may use; the rest stays for the live intake
// Rough cost of one call with a ~1k-token prompt and a short answer. ponytail: estimates, not metered; raise
// them if the dashboard shows a run used more than its count says.
export const NEURONS: Record<string, number> = {
  "@cf/meta/llama-3.3-70b-instruct-fp8-fast": 20,
  "@cf/meta/llama-3.1-8b-instruct-fp8-fast": 5,
};
const cost = (model: string) => NEURONS[model] ?? 20; // an unknown model is priced as the 70B one

type Env = { CF_AI_TOKEN: string; CF_ACCOUNT_ID: string };

// Once stopped, every later call is refused unsent: callers such as triage() catch errors and go on.
// check() at the end of a test fails the run, so a stopped run is never read as a result.
export function budget(limit = DAILY_NEURONS * RUN_SHARE) {
  let used = 0;
  let stopped: string | undefined;
  const stop = (why: string) => new Error((stopped ??= `eval budget reached: ${why}`));
  return {
    used: () => used,
    check() {
      if (stopped) throw new Error(stopped);
    },
    afford(model: string, calls: number) {
      if (used + calls * cost(model) > limit) throw stop(`${calls} calls of ${model} need ${calls * cost(model)} neurons, ${limit - used} left`);
    },
    // Same request as workersAi() in src/model.ts, over REST.
    rest: (e: Env, model: string, f: typeof fetch = fetch): Complete => async (messages) => {
      if (stopped) throw new Error(stopped);
      if (used + cost(model) > limit) throw stop(`${used} of ${limit} neurons used`);
      used += cost(model);
      const res = await f(`https://api.cloudflare.com/client/v4/accounts/${e.CF_ACCOUNT_ID}/ai/run/${model}`, {
        method: "POST",
        headers: { authorization: `Bearer ${e.CF_AI_TOKEN}`, "content-type": "application/json" },
        body: JSON.stringify({ messages, max_tokens: 300 }),
      });
      if (res.status === 429) throw stop("Workers AI said 429 (quota or rate), no retry");
      const out = (await res.json()) as { result?: { response?: unknown } };
      if (out.result?.response == null) throw new Error(`no response: ${res.status} ${JSON.stringify(out).slice(0, 200)}`);
      return responseText(out.result.response);
    },
  };
}

// One per test file (each file runs in its own isolate); vitest.real.config.ts allows one eval file a run.
export const evalBudget = budget();

// The day's run log (evals/.runs/<UTC date>.json, gitignored) with this run added; throws on a second run
// that day unless forced. The same process loading the config twice is the same run.
export function claimRun(log: string | undefined, run: { at: Date; pid: number; args: string; force: boolean }): string {
  const runs = (log ? JSON.parse(log) : []) as { pid: number }[];
  if (runs.some((r) => r.pid === run.pid)) return log!;
  if (runs.length && !run.force)
    throw new Error(`a real eval already ran today (UTC), ${runs.length} run(s): it shares the live intake's quota. Wait for 00:00 UTC, or set EVAL_FORCE=1`);
  return JSON.stringify([...runs, { at: run.at.toISOString(), pid: run.pid, args: run.args, forced: run.force }]);
}
