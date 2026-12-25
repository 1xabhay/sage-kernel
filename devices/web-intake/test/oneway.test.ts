// I7, the one-way rule: no route accepts home data, and no route calls out to home.
import { exports } from "cloudflare:workers";
import { afterEach, expect, it, vi } from "vitest";
import { BASE, HOME_TOKEN, mcp, pull, submit } from "./helpers";

afterEach(() => vi.restoreAllMocks());

const HOME = "http://home.sage.test:8000"; // a mock home host: the cloud must never reach it
const auth = { authorization: `Bearer ${HOME_TOKEN}` };

it("the pull GET ignores home data in the query and headers, and writing verbs change nothing", async () => {
  await submit({ from: "a", want: "before", urgency: "low" }, "192.0.2.1");
  const before = await (await pull()).text();
  const withData = await exports.default.fetch(`${BASE}/owner/asks?cursor=0&memory=owner-diary&home=${HOME}`, {
    headers: { ...auth, "x-home-memory": "owner-diary" },
  });
  expect(await withData.text()).toBe(before);
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    const res = await exports.default.fetch(`${BASE}/owner/asks`, {
      method,
      headers: { ...auth, "content-type": "application/json" },
      body: JSON.stringify({ memory: "owner-diary", asks: [{ want: "planted by home" }] }),
    });
    expect(res.status).toBe(405);
  }
  expect(await (await pull()).text()).toBe(before);
  expect(before).not.toContain("owner-diary");
});

it("every route, given a home host, makes 0 outbound requests", async () => {
  const spy = vi.spyOn(globalThis, "fetch");
  const body = JSON.stringify({ home: HOME, callback: `${HOME}/asks` });
  for (const path of ["/", "/mcp", "/owner/asks", "/owner/ask/1", "/nope"])
    for (const method of ["GET", "POST"])
      await exports.default.fetch(`${BASE}${path}?home=${HOME}`, {
        method,
        headers: { ...auth, "content-type": "application/json", accept: "application/json, text/event-stream" },
        body: method === "POST" ? body : undefined,
      });
  await mcp("tools/list", {});
  const token = (await submit({ from: HOME, want: `call ${HOME}/x`, urgency: "normal" }, "192.0.2.2")).content[0].text;
  await mcp("tools/call", { name: "get_status", arguments: { token } });
  await pull();
  expect(spy).not.toHaveBeenCalled();
});
