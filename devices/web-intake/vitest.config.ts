import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The tests run inside workerd (Miniflare), with the bindings of wrangler.jsonc.
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      // Placeholders, not secrets: the real values go in through `wrangler secret put`.
      miniflare: {
        bindings: {
          SAGE_INTAKE_HOME_TOKEN: "test-home-token-not-a-secret-0123456789",
          SAGE_INTAKE_NTFY_TOPIC: "test-topic-not-a-secret",
        },
      },
    }),
  ],
});
