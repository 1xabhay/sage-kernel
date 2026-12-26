import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// A fresh VAPID key for each run, so no private key sits in git (the same JWK `make vapid` prints).
const vapid = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
const VAPID_JWK = JSON.stringify(await crypto.subtle.exportKey("jwk", vapid.privateKey));

// Integration check only: the union of the lanes' test bindings (all placeholders).
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      remoteBindings: false,
      miniflare: {
        bindings: {
          SAGE_INTAKE_OWNER_SECRET: "test-only-not-a-secret-".padEnd(43, "0"),
          SAGE_INTAKE_ICS_URL: "https://calendar.example/secret.ics",
          SAGE_INTAKE_TURNSTILE_SECRET: "1x0000000000000000000000000000000AA",
          SAGE_INTAKE_SESSION_KEY: "test-only-session-key-not-a-secret-000000",
          SAGE_INTAKE_HOME_TOKEN: "test-home-token-not-a-secret-0123456789",
          SAGE_INTAKE_VAPID_PRIVATE: VAPID_JWK,
          SAGE_INTAKE_OWNER_NAME: "Test Owner",
          SAGE_INTAKE_ABOUT: "# About\n\nTest about, from the secret.\n\n## Private\n\nTest private note.\n",
        },
      },
    }),
  ],
  // test-real/ uses the real model and the owner's quota: only vitest.real.config.ts runs it.
  test: { setupFiles: ["./test/setup.ts"], include: ["test/**/*.test.ts"] },
});
