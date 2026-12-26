// The visitor's return link (plan C8): the first chat turn that stores the ask gives a private link with a
// random 128-bit token. Only its hash is kept. The link shows the ask's status, and once the owner approves,
// the released reply. An unknown or erased token is 404.
import { exports } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { sha256 } from "../src/db";
import type { Message } from "../src/model";
import { LIMITS } from "../src/visitor";
import { BASE, fakeOutside, intakeStub, ownerSession, pullAll, withModel } from "./helpers";

afterEach(() => vi.restoreAllMocks());

const go = (path: string, init?: RequestInit) => exports.default.fetch(BASE + path, { redirect: "manual", ...init });
const get = (link: string, ip = "203.0.113.200") => exports.default.fetch(link, { headers: { "cf-connecting-ip": ip } });
const field = (html: string, name: string) => html.match(new RegExp(`name="${name}" value="([^"]*)"`))?.[1] ?? "";
const LINK = new RegExp(`^${BASE.replace(/\./g, "\\.")}/visitor/reply/[0-9a-f]{32}$`);

// The chat fills the ask from the visitor's first word; the draft names the claimed sender.
const model = async (m: Message[]) => {
  if (m[0].content.startsWith("You write a short reply")) return `DRAFT-FOR-${m[1].content.match(/From \(claimed\): (\S+)/)![1]}`;
  const name = [...m].reverse().find((x) => x.role === "user")!.content.match(/<visitor>(\w+)/)![1];
  return `Noted.\nASK {"from":"${name}","contact":"${name}@example.com","want":"WANT-${name}","urgency":"low"}`;
};

// A visitor's chat: returns each turn's JSON.
async function chat(ip: string) {
  const post = (path: string, body: unknown, headers: Record<string, string> = {}) =>
    go(path, {
      method: "POST",
      headers: { "content-type": "application/json", "cf-connecting-ip": ip, ...headers },
      body: JSON.stringify(body),
    });
  const { session } = (await (await post("/visitor/session", { token: crypto.randomUUID() })).json()) as { session: string };
  return async (text: string) =>
    (await (await post("/visitor/chat", { text }, { authorization: `Bearer ${session}` })).json()) as { reply: string; link?: string };
}

// One visitor's ask, through the chat: its return link and its id.
async function ask(name: string, ip: string) {
  const say = await chat(ip);
  const { link } = await withModel(model, () => say(`${name} would like a call`));
  const id = (await pullAll()).find((a) => a.want === `WANT-${name}`)!.id;
  return { say, link: link!, id };
}

async function approve(id: string) {
  const { cookie, csrf } = await ownerSession();
  const html = await withModel(model, async () => (await go(`/owner/ask/${id}`, { headers: { cookie } })).text());
  const res = await go(`/owner/ask/${id}`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded", cookie },
    body: new URLSearchParams({ decision: "approve", hash: field(html, "hash"), csrf }).toString(),
  });
  expect(res.status).toBe(200);
}

// The reply sits in a wrapping box: no <pre>, no monospace (owner, 2026-12-25: the page "can do better").
const released = (html: string) => html.match(/<div class="box">([\s\S]*?)<\/div>/)?.[1];

describe("the visitor's return link", () => {
  it("the turn that stores the ask gives the link once; later turns give none", async () => {
    fakeOutside();
    const { say, link } = await ask("Ann", "203.0.113.1");
    expect(link).toMatch(LINK);
    expect((await withModel(model, () => say("Ann again"))).link).toBeUndefined();
  });

  it("before approval it says the owner has not replied yet; after, it shows the released text exactly", async () => {
    fakeOutside();
    const { link, id } = await ask("Cy", "203.0.113.2");
    const before = await get(link);
    expect(before.status).toBe(200);
    const page = await before.text();
    expect(page).toContain("Test Owner has not replied yet.");
    expect(page).not.toContain("Status:"); // no jargon
    expect(page).not.toContain("DRAFT-FOR-Cy");

    await approve(id);
    const after = await (await get(link)).text();
    expect(after).toContain("Test Owner replied:");
    expect(after).not.toContain("not replied yet");
    expect(after).not.toContain("<pre");
    const outbox = await runInDurableObject(intakeStub(), (_o, s) =>
      String(s.storage.sql.exec("SELECT text FROM outbox WHERE askId = ?", id).one().text),
    );
    expect(outbox).toBe("DRAFT-FOR-Cy");
    expect(released(after)).toBe(outbox);
  });

  it("reads well on a phone: the shared style, allowed by its hash, wraps the reply", async () => {
    fakeOutside();
    const { link, id } = await ask("Jo", "203.0.113.9");
    await approve(id);
    const res = await get(link);
    const html = await res.text();
    const css = html.match(/<style>([\s\S]*?)<\/style>/)![1];
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(css));
    expect(res.headers.get("content-security-policy")).toContain(`style-src 'sha256-${btoa(String.fromCharCode(...new Uint8Array(digest)))}'`);
    expect(html).toContain('name="viewport"');
    expect(css).toMatch(/\.box\{[^}]*white-space:pre-wrap/);
    expect(css).toMatch(/\.box\{[^}]*overflow-wrap:anywhere/); // a long URL wraps at 320px
    expect(css).not.toContain("monospace");
  });

  it("a declined ask says so plainly", async () => {
    fakeOutside();
    const { link, id } = await ask("Kai", "203.0.113.10");
    await runInDurableObject(intakeStub(), (_o, s) => void s.storage.sql.exec("UPDATE asks SET status = 'declined' WHERE id = ?", id));
    const html = await (await get(link)).text();
    expect(html).toContain("Test Owner can't help with this one.");
    expect(html).not.toContain("not replied yet");
  });

  it("a wrong, short or malformed token is 404 with no detail", async () => {
    fakeOutside();
    const { link } = await ask("Dee", "203.0.113.3");
    const token = link.split("/").pop()!;
    const wrong = [`${"0".repeat(31)}1`, token.slice(0, 31), `${token}0`, token.toUpperCase(), "x".repeat(32), ""];
    for (const t of wrong) {
      const res = await get(`${BASE}/visitor/reply/${t}`);
      expect(res.status, t).toBe(404);
      expect(await res.text(), t).toBe("");
    }
  });

  it("after erase the link is 404, and its hash is gone", async () => {
    fakeOutside();
    const { link } = await ask("Eve", "203.0.113.4");
    expect((await get(link)).status).toBe(200);
    const { cookie, csrf } = await ownerSession();
    const erased = await go("/owner/erase", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded", cookie },
      body: new URLSearchParams({ contact: "Eve@example.com", csrf }).toString(),
    });
    expect(erased.status).toBe(303);
    const res = await get(link);
    expect(res.status).toBe(404);
    expect(await res.text()).toBe("");
    const hash = await sha256(link.split("/").pop()!);
    expect(await dump()).not.toContain(hash);
  });

  it("the token is never stored in plain text; only its hash is", async () => {
    fakeOutside();
    const { link } = await ask("Fay", "203.0.113.5");
    const token = link.split("/").pop()!;
    const all = await dump();
    expect(all).not.toContain(token);
    expect(all).toContain(await sha256(token));
  });

  it("the page carries no other contact's data", async () => {
    fakeOutside();
    const gus = await ask("Gus", "203.0.113.6");
    const hal = await ask("Hal", "203.0.113.7");
    await approve(gus.id);
    await approve(hal.id);
    const page = await (await get(gus.link)).text();
    expect(released(page)).toBe("DRAFT-FOR-Gus");
    for (const other of ["Hal", "WANT-Hal", "DRAFT-FOR-Hal", "Hal@example.com", hal.id, hal.link.split("/").pop()!])
      expect(page).not.toContain(other);
  });

  it(`one line may open links ${LIMITS.replyViewsPerDay} times a day, then 429; its /64 shares the cap`, async () => {
    fakeOutside();
    const { link } = await ask("Ivy", "203.0.113.8");
    for (let i = 0; i < LIMITS.replyViewsPerDay; i++) expect((await get(link, `2001:db8:99:1::${i + 1}`)).status).toBe(200);
    expect((await get(link, "2001:db8:99:1:ffff::1")).status).toBe(429);
    expect((await get(`${BASE}/visitor/reply/${"0".repeat(32)}`, "2001:db8:99:1::1")).status).toBe(429);
    expect((await get(link, "2001:db8:99:2::1")).status).toBe(200);
  });
});

// Every row of every table, as one string.
const dump = () =>
  runInDurableObject(intakeStub(), (_o, s) => {
    const sql = s.storage.sql;
    const tables = sql
      .exec("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\' AND name NOT LIKE 'sqlite%'")
      .toArray()
      .map((r) => String(r.name));
    return JSON.stringify(tables.map((t) => sql.exec(`SELECT * FROM ${t}`).toArray()));
  });
