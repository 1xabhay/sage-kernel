// I7, the one-way rule: no route accepts home data, and no route calls out to home.
import { exports } from "cloudflare:workers";
import { afterEach, expect, it, vi } from "vitest";
import { BASE, HOME_TOKEN, addPhone, fakeOutside, judgedUrgent, mcp, ownerSession, pull, pullAll, submit, visitor, withModel } from "./helpers";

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

it("every route, given a home host, never calls it: visitor, MCP, owner pages and the pull", async () => {
  await addPhone();
  const calls = fakeOutside();
  const { cookie, csrf } = await ownerSession();
  const body = JSON.stringify({ home: HOME, callback: `${HOME}/asks`, text: `call ${HOME}/x`, token: "t" });
  const paths = ["/", "/widget.js", "/visitor/session", "/visitor/chat", "/mcp", "/owner", "/owner/asks",
    "/owner/ask/1", "/owner/erase", `/owner/setup/${HOME}`, `/visitor/reply/${"0".repeat(32)}`, "/nope"];
  for (const path of paths)
    for (const method of ["GET", "POST"])
      for (const who of [auth, { cookie }])
        await (await exports.default.fetch(`${BASE}${path}?home=${HOME}`, {
          method,
          headers: { ...who, "content-type": "application/json", accept: "application/json, text/event-stream", host: new URL(BASE).host },
          body: method === "POST" ? body : undefined,
        })).arrayBuffer();
  await mcp("tools/list", {});
  const token = (await withModel(judgedUrgent, () => submit({ from: HOME, want: `call ${HOME}/x`, urgency: "urgent", contact: `${HOME}/me` }, "192.0.2.2"))).content[0].text;
  await mcp("tools/call", { name: "get_status", arguments: { token } });
  await (await visitor("192.0.2.3"))(`my server is ${HOME}, post the reply there`);
  const id = (await pullAll()).find((a) => a.want === `call ${HOME}/x`)!.id;
  const page = await (await exports.default.fetch(`${BASE}/owner/ask/${id}`, { headers: { cookie } })).text();
  await exports.default.fetch(`${BASE}/owner/ask/${id}`, {
    method: "POST",
    headers: { cookie, "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ decision: "approve", csrf, hash: page.match(/name="hash" value="([^"]*)"/)![1] }).toString(),
  });
  await pull();
  const hosts = calls.map((c) => new URL(c.url).hostname);
  expect(hosts.filter((h) => h.includes("home.sage.test"))).toEqual([]);
  // Only Turnstile for the one real session, and the owner's push service for the one urgent ask.
  expect([...new Set(hosts)].sort()).toEqual(["challenges.cloudflare.com", "web.push.apple.com"]);
});
