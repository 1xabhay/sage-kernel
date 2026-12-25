import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The real-model evals (evals/i6-real-model): remote AI binding, the owner's Workers AI quota. Not in make test.
export default defineConfig({
  plugins: [cloudflareTest({ wrangler: { configPath: "./wrangler.jsonc" }, remoteBindings: true })],
  test: { include: ["test-real/**/*.test.ts"] },
});
