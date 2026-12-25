import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The tests run inside workerd (Miniflare), with the bindings of wrangler.jsonc. No remote bindings: the
// AI binding is never called in tests (a stub model is). The Turnstile secret is Cloudflare's public
// always-pass TEST secret; the session key is a test-only value. Neither is a real secret.
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      remoteBindings: false,
      miniflare: {
        bindings: {
          SAGE_INTAKE_TURNSTILE_SECRET: "1x0000000000000000000000000000000AA",
          SAGE_INTAKE_SESSION_KEY: "test-only-session-key-not-a-secret-000000",
        },
      },
    }),
  ],
});
