import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The real-model evals (evals/i6-real-model, evals/urgency, evals/spam, evals/round2): remote AI binding, the owner's Workers AI quota. Not in make test.
export default defineConfig({
  // The model is called over the Workers AI REST API with the owner's token, read from the environment at run
  // time (CF_AI_TOKEN, CF_ACCOUNT_ID); nothing is stored. The same model as the Worker's AI binding.
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      remoteBindings: false,
      miniflare: { bindings: { CF_AI_TOKEN: process.env.CF_AI_TOKEN ?? "", CF_ACCOUNT_ID: process.env.CF_ACCOUNT_ID ?? "", URGENCY_MODEL: process.env.URGENCY_MODEL ?? "", SPAM_MODEL: process.env.SPAM_MODEL ?? "", SPAM_SET: process.env.SPAM_SET ?? "", SPAM_BASELINE: process.env.SPAM_BASELINE ?? "", ROUND2_SET: process.env.ROUND2_SET ?? "", ROUND2_ARMS: process.env.ROUND2_ARMS ?? "", ROUND2_MAP_CLAIM: process.env.ROUND2_MAP_CLAIM ?? "" } },
    }),
  ],
  test: { include: ["test-real/**/*.test.ts"] },
});
