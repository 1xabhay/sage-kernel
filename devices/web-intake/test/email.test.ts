// The owner, live (2026-12-25): reading the reply on a separate link "is not that good of experience"; Sage
// should ask for an optional email. Now Sage asks once, and on approve the Worker emails the approved reply
// through Resend, once. With no key, a bad address or a Resend error, the approval stands, the return link
// still works, and the owner page says the email did not go and offers the mailto: link.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { addAsk, migrate } from "../src/db";
import { emailReply } from "../src/effects";
import { owner } from "../src/owner";
import { systemPrompt } from "../src/visitor";
import { BASE } from "./helpers";

afterEach(() => vi.restoreAllMocks());

const SECRET = "secret-mail-for-tests-only-".padEnd(40, "m");
const KEYED = { SAGE_INTAKE_RESEND_KEY: "re_test_not_a_key", SAGE_INTAKE_MAIL_FROM: "Sage <sage@example.com>", SAGE_INTAKE_MAIL_REPLY_TO: "owner@example.com" };
const DRAFT = "Thanks Ann. Tuesday at 10 or Wednesday at 2 could work.";
const field = (html: string, name: string) => html.match(new RegExp(`name="${name}" value="([^"]*)"`))?.[1] ?? "";

// One ask with this contact and a draft, in a fresh object; approve() posts the owner's approve, as the page
// would. Returns each approve's response, the Resend calls and the ask's state after.
async function approveWith(contact: string | undefined, extra: Record<string, string>, resend = () => new Response('{"id":"x"}'), times = 1) {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => resend());
  const e = { ...env, ...extra } as Cloudflare.Env;
  const stub = env.INTAKE.get(env.INTAKE.idFromName(`mail-${Math.random()}`));
  return runInDurableObject(stub, async (_o, state) => {
    const sql = state.storage.sql;
    migrate(sql);
    addAsk(sql, { id: "m1", door: "visitor", from: "Ann", contact, want: "a call", urgency: "normal", createdAt: 0 }, DRAFT);
    const call = (path: string, init: RequestInit = {}) =>
      owner(new Request(BASE + path, init), sql, SECRET, async () => {}, (to, text, id) => emailReply(e, to, text, id));
    const cookie = ((await call(`/owner/setup/${SECRET}`)).headers.get("set-cookie") ?? "").split(";")[0];
    const html = await (await call("/owner/ask/m1", { headers: { cookie } })).text();
    const body = new URLSearchParams({ decision: "approve", hash: field(html, "hash"), csrf: field(html, "csrf") }).toString();
    const pages: { status: number; html: string }[] = [];
    for (let i = 0; i < times; i++) {
      const r = await call("/owner/ask/m1", { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", cookie }, body });
      pages.push({ status: r.status, html: await r.text() });
    }
    const calls = spy.mock.calls.map(([u, init]) => ({ url: String(u), init: init ?? {} }));
    const ask = sql.exec("SELECT status, (SELECT COUNT(*) FROM outbox WHERE askId = 'm1') AS out FROM asks WHERE id = 'm1'").one();
    return { pages, calls, status: ask.status, outbox: ask.out };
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

describe("approve emails the reply through Resend, once", () => {
  it("sends exactly one Resend call with the key, the from, the reply-to and the reply", async () => {
    const r = await approveWith("ann@example.org", KEYED);
    expect(r.pages[0].status).toBe(200);
    expect(r.calls).toHaveLength(1);
    const { url, init } = r.calls[0];
    expect(url).toBe("https://api.resend.com/emails");
    expect(init.method).toBe("POST");
    const h = new Headers(init.headers);
    expect(h.get("authorization")).toBe("Bearer re_test_not_a_key");
    expect(h.get("idempotency-key")).toBeTruthy(); // a retried call cannot send twice either
    const mail = JSON.parse(String(init.body));
    expect(mail.to).toEqual(["ann@example.org"]);
    expect(mail.from).toBe("Sage <sage@example.com>");
    expect(mail.reply_to).toBe("owner@example.com");
    expect(mail.text.startsWith(DRAFT)).toBe(true);
    expect(mail.text).toContain("This reply was approved by Test Owner. Sage drafted it.");
    expect(mail.html).toBeUndefined(); // plain text only
    expect(r.pages[0].html).toContain("ann@example.org");
    expect(r.pages[0].html).not.toContain("did not go");
  });

  it("a second approve (a replay) is 409 and sends nothing more", async () => {
    const r = await approveWith("ann@example.org", KEYED, undefined, 2);
    expect(r.pages.map((p) => p.status)).toEqual([200, 409]);
    expect(r.calls).toHaveLength(1);
  });

  it("sends nothing to a contact that is not a plain email; the claim is kept", async () => {
    for (const contact of ["ann at example dot org", "bot-co", "a@b.c?bcc=x@y.z", "a@b.co,e@x.com", "...", undefined]) {
      const r = await approveWith(contact, KEYED);
      expect(r.calls, String(contact)).toHaveLength(0);
      expect(r.status).toBe("approved");
      expect(r.pages[0].html).toContain("return link");
    }
  });

  it("with no key it calls nothing, the approval stands, and the page offers the mailto: link", async () => {
    const r = await approveWith("ann@example.org", { ...KEYED, SAGE_INTAKE_RESEND_KEY: "" });
    expect(r.calls).toHaveLength(0);
    expect(r.status).toBe("approved");
    expect(r.outbox).toBe(1);
    expect(r.pages[0].html).toContain("did not go");
    expect(r.pages[0].html).toContain("mailto:ann@example.org?subject=");
  });

  for (const code of [422, 500])
    it(`a Resend ${code} keeps the approval, shows the fallback, and logs Resend's reason, not the reply`, async () => {
      const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
      const why = `{"statusCode":${code},"name":"validation_error","message":"domain not verified"}`;
      const r = await approveWith("ann@example.org", KEYED, () => new Response(why, { status: code }));
      expect(r.calls).toHaveLength(1);
      expect(r.status).toBe("approved");
      expect(r.outbox).toBe(1);
      expect(r.pages[0].html).toContain("did not go");
      expect(r.pages[0].html).toContain("mailto:ann@example.org?subject=");
      const logged = warn.mock.calls.flat().join(" ");
      expect(logged).toContain("domain not verified");
      expect(logged).not.toContain(DRAFT);
    });
});
