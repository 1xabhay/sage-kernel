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

// Live, the Worker still got 429 with a token set (2026-12-25), and the log held only the status. ntfy's
// error body (a code and a reason, never visitor text) is logged too, so the cause can be read.
describe("a failed push", () => {
  it("logs ntfy's own reason, not just the status", async () => {
    const body = '{"code":42901,"http":429,"error":"limit reached: too many requests"}';
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(body, { status: 429 }));
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    await runInDurableObject(fresh(), async (_o, { storage: { sql } }) => {
      await pushUrgent(sql, env, "https://x.example", "abc123", Date.now());
    });
    expect(warn.mock.calls.flat().join(" ")).toContain("42901");
    fetchSpy.mockRestore();
    warn.mockRestore();
  });
});
