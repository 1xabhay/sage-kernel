import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { defineConfig } from "vitest/config";
import { claimRun } from "./test-real/budget";

// The eval cap (test-real/budget.ts): these runs share the live intake's Workers AI quota. One eval file a run,
// as the budget counts per file, and one run a UTC day unless EVAL_FORCE=1, logged in evals/.runs (gitignored).
const args = process.argv.slice(process.argv.indexOf("run") + 1).filter((a) => !a.startsWith("-") && !a.includes("vitest.real"));
if (args.length !== 1) throw new Error("name one eval file to run, e.g. `npx vitest run -c vitest.real.config.ts phishing`");
const runs = `${import.meta.dirname}/evals/.runs`;
const day = `${runs}/${new Date().toISOString().slice(0, 10)}.json`;
mkdirSync(runs, { recursive: true });
writeFileSync(day, claimRun(existsSync(day) ? readFileSync(day, "utf8") : undefined, { at: new Date(), pid: process.pid, args: args[0], force: process.env.EVAL_FORCE === "1" }));

// The real-model evals (evals/i6-real-model, evals/urgency, evals/spam, evals/phishing): remote AI binding, the owner's Workers AI quota. Not in make test.
export default defineConfig({
  // The model is called over the Workers AI REST API with the owner's token, read from the environment at run
  // time (CF_AI_TOKEN, CF_ACCOUNT_ID); nothing is stored. The same model as the Worker's AI binding.
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      remoteBindings: false,
      miniflare: { bindings: { CF_AI_TOKEN: process.env.CF_AI_TOKEN ?? "", CF_ACCOUNT_ID: process.env.CF_ACCOUNT_ID ?? "", URGENCY_MODEL: process.env.URGENCY_MODEL ?? "", SPAM_MODEL: process.env.SPAM_MODEL ?? "", SPAM_SET: process.env.SPAM_SET ?? "", SPAM_BASELINE: process.env.SPAM_BASELINE ?? "", PHISHING_PART: process.env.PHISHING_PART ?? "" } },
    }),
  ],
  test: { include: ["test-real/**/*.test.ts"] },
});
