import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The tests run inside workerd (Miniflare), with the bindings of wrangler.jsonc. The owner secret here is a
// test value, not a real one: the real one goes in through `wrangler secret put SAGE_INTAKE_OWNER_SECRET`.
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      miniflare: { bindings: { SAGE_INTAKE_OWNER_SECRET: "test-only-not-a-secret-".padEnd(43, "0") } },
    }),
  ],
});
