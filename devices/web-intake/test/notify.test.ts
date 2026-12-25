// ntfy.sh limits anonymous senders by IP, and Workers share their IPs: live, the first push got 429
// (2026-12-25). With SAGE_INTAKE_NTFY_TOKEN set, the push is sent as the owner's ntfy account.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { describe, expect, it, vi } from "vitest";
import { pushUrgent } from "../src/notify";

const fresh = () => env.INTAKE.getByName(`notify-${Math.random()}`);

async function pushWith(extra: Record<string, string>) {
  const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}"));
  await runInDurableObject(fresh(), async (_o, { storage: { sql } }) => {
    await pushUrgent(sql, { ...env, ...extra } as Cloudflare.Env, "https://x.example", "abc123", Date.now());
  });
  const call = spy.mock.calls.find(([u]) => String(u).startsWith("https://ntfy.sh/"));
  spy.mockRestore();
  return new Headers(call?.[1]?.headers);
}

describe("the urgent push", () => {
  it("is sent as the owner's ntfy account when SAGE_INTAKE_NTFY_TOKEN is set", async () => {
    expect((await pushWith({ SAGE_INTAKE_NTFY_TOKEN: "tk_testtoken" })).get("authorization")).toBe("Bearer tk_testtoken");
  });
  it("carries no authorization header without a token", async () => {
    expect((await pushWith({ SAGE_INTAKE_NTFY_TOKEN: "" })).get("authorization")).toBeNull();
  });
});
