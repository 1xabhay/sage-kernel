import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The real-model evals (evals/i6-real-model): remote AI binding, the owner's Workers AI quota. Not in make test.
export default defineConfig({
  // The model is called over the Workers AI REST API with the owner's token, read from the environment at run
  // time (CF_AI_TOKEN, CF_ACCOUNT_ID); nothing is stored. The same model as the Worker's AI binding.
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      remoteBindings: false,
      miniflare: { bindings: { CF_AI_TOKEN: process.env.CF_AI_TOKEN ?? "", CF_ACCOUNT_ID: process.env.CF_ACCOUNT_ID ?? "" } },
    }),
  ],
  test: { include: ["test-real/**/*.test.ts"] },
});
