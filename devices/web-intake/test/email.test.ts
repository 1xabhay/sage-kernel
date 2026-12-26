// The owner, live (2026-12-25): reading the reply on a separate link "is not that good of experience"; Sage
// should ask for an optional email. The owner wants nothing third-party: on approve, the page's first thing is
// one button that opens the owner's own mail app with the reply filled in (mailto:). The owner taps Send, from
// their real address, so the visitor's answer comes straight back. The Worker sends no email itself.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { addAsk, migrate } from "../src/db";
import { owner } from "../src/owner";
import { systemPrompt } from "../src/visitor";
import { BASE } from "./helpers";

afterEach(() => vi.restoreAllMocks());

const SECRET = "secret-mail-for-tests-only-".padEnd(40, "m");
const DRAFT = "Thanks Ann. Tuesday at 10 or Wednesday at 2 could work.";
const field = (html: string, name: string) => html.match(new RegExp(`name="${name}" value="([^"]*)"`))?.[1] ?? "";
const mailLink = (html: string) => html.match(/<a class="go" href="(mailto:[^"]*)">Send the reply from your mail app<\/a>/)?.[1];

// One ask with this contact and a draft, in a fresh object; the owner approves it `times` times, as the page
// would. Returns each response and every fetch made.
async function approveWith(contact: string | undefined, times = 1) {
  const spy = vi.spyOn(globalThis, "fetch");
  const stub = env.INTAKE.get(env.INTAKE.idFromName(`mail-${Math.random()}`));
  return runInDurableObject(stub, async (_o, state) => {
    const sql = state.storage.sql;
    migrate(sql);
    addAsk(sql, { id: "m1", door: "visitor", from: "Ann", contact, want: "a call", urgency: "normal", createdAt: 0 }, DRAFT);
    const call = (path: string, init: RequestInit = {}) => owner(new Request(BASE + path, init), sql, SECRET, async () => {});
    const cookie = ((await call(`/owner/setup/${SECRET}`)).headers.get("set-cookie") ?? "").split(";")[0];
    const html = await (await call("/owner/ask/m1", { headers: { cookie } })).text();
    const body = new URLSearchParams({ decision: "approve", hash: field(html, "hash"), csrf: field(html, "csrf") }).toString();
    const pages: { status: number; html: string }[] = [];
    for (let i = 0; i < times; i++) {
      const r = await call("/owner/ask/m1", { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", cookie }, body });
      pages.push({ status: r.status, html: await r.text() });
    }
    return { pages, fetches: spy.mock.calls.length, status: sql.exec("SELECT status FROM asks WHERE id = 'm1'").one().status };
  });
}

describe("Sage asks for an email, clearly optional", () => {
  it("the chat prompt asks once for an email the visitor may skip, and never to invent one", () => {
    const p = systemPrompt("about").toLowerCase();
    expect(p).toContain("email");
    expect(p).toContain("optional");
    expect(p).toContain("skip");
    expect(p).toMatch(/never (make up|invent)/);
  });
});

describe("approve lands on one button: send the reply from your mail app", () => {
  it("the first thing after the title is the mail button, filled with the reply and one line, and nothing is fetched", async () => {
    const r = await approveWith("ann@example.org");
    expect(r.pages[0].status).toBe(200);
    expect(r.fetches).toBe(0); // the Worker sends no email
    const html = r.pages[0].html;
    const link = mailLink(html);
    expect(link).toBeTruthy();
    expect(html.indexOf("</h1>") + 5).toBe(html.indexOf('<a class="go"')); // first on the page
    const u = new URL(link!.replace(/&amp;/g, "&"));
    expect(u.pathname).toBe("ann@example.org");
    const body = decodeURIComponent(link!.replace(/&amp;/g, "&").split("&body=")[1]);
    expect(body.startsWith(DRAFT)).toBe(true);
    expect(body).toContain("Sage drafted this; I approved it.");
  });

  it("a second approve (a replay) is 409", async () => {
    const r = await approveWith("ann@example.org", 2);
    expect(r.pages.map((p) => p.status)).toEqual([200, 409]);
  });

  it("no button for a contact that is not a plain email: the reply is on their link; the claim is kept", async () => {
    for (const contact of ["ann at example dot org", "bot-co", "a@b.c?bcc=x@y.z", "a@b.co,e@x.com", "a%2Cb@x.com", "...", undefined]) {
      const r = await approveWith(contact);
      expect(r.status, String(contact)).toBe("approved");
      expect(r.pages[0].html, String(contact)).not.toContain("mailto:");
      expect(r.pages[0].html).toContain("They can read it at their link");
    }
  });
});
