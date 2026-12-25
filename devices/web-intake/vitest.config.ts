import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// The tests run inside workerd (Miniflare), with the bindings of wrangler.jsonc.
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      // A placeholder: the tests stub fetch, so nothing goes out.
      miniflare: { bindings: { SAGE_INTAKE_ICS_URL: "https://calendar.example/secret.ics" } },
    }),
  ],
});
