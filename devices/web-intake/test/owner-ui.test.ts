// The owner's pages are read on a phone (owner, 2026-12-25: "not easy to read, understand or navigate").
// Asks that need the owner come first, urgent at the top; each card says who, how they came, when, and a
// short preview; the ask page has a way back, the draft, two clear buttons and the erase for that contact.
// The style is inline and allowed only by its own hash, so the CSP stays default-src 'none' otherwise.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { describe, expect, it } from "vitest";
import { addAsk, migrate } from "../src/db";
import { owner } from "../src/owner";
import type { Ask } from "../src/types";
import { BASE } from "./helpers";

const SECRET = "secret-ui-for-tests-only-".padEnd(40, "u");
const HOUR = 3_600_000;
const NOW = Date.now();

async function signedIn(fn: (get: (path: string) => Promise<Response>, sql: SqlStorage) => Promise<void>) {
  const stub = env.INTAKE.get(env.INTAKE.idFromName(`owner-ui-${Math.random()}`));
  await runInDurableObject(stub, async (_o, state) => {
    const sql = state.storage.sql;
    migrate(sql);
    const call = (path: string, init: RequestInit = {}) => owner(new Request(BASE + path, init), sql, SECRET, async () => {});
    const cookie = ((await call(`/owner/setup/${SECRET}`)).headers.get("set-cookie") ?? "").split(";")[0];
    await fn((path) => call(path, { headers: { cookie } }), sql);
  });
}
const seed = (sql: SqlStorage, ask: Partial<Ask> & { id: string }, draft = "") =>
  addAsk(sql, { door: "visitor", from: "Ann", want: "a call", urgency: "normal", createdAt: NOW, ...ask }, draft);

async function cspAllowsItsStyle(res: Response) {
  const html = await res.text();
  const css = html.match(/<style>([\s\S]*?)<\/style>/)?.[1];
  expect(css, "the page carries its style").toBeTruthy();
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(css));
  const hash = btoa(String.fromCharCode(...new Uint8Array(digest)));
  const csp = res.headers.get("content-security-policy") ?? "";
  expect(csp).toContain("default-src 'none'");
  expect(csp).toContain(`style-src 'sha256-${hash}'`);
  return html;
}

describe("owner pages read well on a phone", () => {
  it("the list puts what needs the owner first, urgent on top, with who, how, when and a preview", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "n1", from: "Ann", contact: "ann@example.com", want: "NORMAL-ASK", createdAt: NOW - 2 * HOUR });
      seed(sql, { id: "u1", door: "agent", from: "Bot", contact: "bot-co", urgency: "urgent", want: "URGENT-ASK " + "x".repeat(300) });
      seed(sql, { id: "d1", from: "Dee", want: "DONE-ASK" });
      sql.exec("UPDATE asks SET status = 'declined' WHERE id = 'd1'");

      const html = await cspAllowsItsStyle(await get("/owner"));
      const at = (s: string) => html.indexOf(s);
      expect(at("Needs you")).toBeGreaterThan(-1);
      expect(at("URGENT-ASK")).toBeLessThan(at("NORMAL-ASK")); // urgent first
      expect(at("NORMAL-ASK")).toBeLessThan(at("Done"));
      expect(at("Done")).toBeLessThan(at("DONE-ASK")); // decided asks below
      expect(html).toContain("Urgent");
      expect(html).toContain("via an agent");
      expect(html).toContain("via the website chat");
      expect(html).toContain("2 h ago");
      expect(html).not.toContain("x".repeat(300)); // a preview, not the whole ask
      expect(html).toContain("Unverified"); // names are what the sender claims
      expect(html).toContain('href="/owner/ask/u1"');
    }));

  it("spam sits in a collapsed Probably spam section at the bottom, never in Needs you, and still opens", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "n1", want: "REAL-ASK" });
      seed(sql, { id: "s1", from: "Seo Co", want: "SPAM-ASK", urgency: "urgent" });
      seed(sql, { id: "d1", want: "DONE-ASK" });
      sql.exec("UPDATE asks SET class = 'spam' WHERE id = 's1'");
      sql.exec("UPDATE asks SET status = 'declined' WHERE id = 'd1'");
      const html = await cspAllowsItsStyle(await get("/owner"));
      const at = (s: string) => html.indexOf(s);
      expect(html).toMatch(/<details[^>]*><summary>Probably spam \(1\)<\/summary>/); // closed by default
      expect(at("REAL-ASK")).toBeLessThan(at("Probably spam"));
      expect(at("DONE-ASK")).toBeLessThan(at("Probably spam"));
      expect(at("Probably spam")).toBeLessThan(at("SPAM-ASK"));
      expect(at("SPAM-ASK")).toBeLessThan(at("Phone alerts"));
      expect(html).toContain('href="/owner/ask/s1"');
      expect(await (await get("/owner/ask/s1")).text()).toContain("SPAM-ASK");
    }));

  it("pitches sit in their own collapsed section, after Done and before Probably spam, and still open", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "n1", want: "REAL-ASK" });
      seed(sql, { id: "p1", from: "Growth Co", want: "PITCH-ASK" });
      seed(sql, { id: "s1", want: "SPAM-ASK" });
      seed(sql, { id: "d1", want: "DONE-ASK" });
      sql.exec("UPDATE asks SET class = 'pitch' WHERE id = 'p1'");
      sql.exec("UPDATE asks SET class = 'spam' WHERE id = 's1'");
      sql.exec("UPDATE asks SET status = 'declined' WHERE id = 'd1'");
      const html = await cspAllowsItsStyle(await get("/owner"));
      const at = (s: string) => html.indexOf(s);
      expect(html).toMatch(/<details[^>]*><summary>Pitches \(1\)<\/summary>/); // closed by default
      expect(at("REAL-ASK")).toBeLessThan(at("DONE-ASK"));
      expect(at("DONE-ASK")).toBeLessThan(at("Pitches (1)"));
      expect(at("Pitches (1)")).toBeLessThan(at("PITCH-ASK"));
      expect(at("PITCH-ASK")).toBeLessThan(at("Probably spam"));
      expect(await (await get("/owner/ask/p1")).text()).toContain("PITCH-ASK");
    }));

  it("an ask also seen as a blast says so on its card", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "b1", want: "BLAST-ASK", urgency: "urgent" });
      sql.exec("UPDATE asks SET blasted = 1");
      expect(await (await get("/owner")).text()).toContain("Also seen as a blast");
    }));

  it("with only spam open, Needs you says nothing needs the owner", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "s1", want: "SPAM-ASK" });
      sql.exec("UPDATE asks SET class = 'spam'");
      expect(await (await get("/owner")).text()).toContain("Nothing needs you");
    }));

  it("an empty inbox says so", () =>
    signedIn(async (get) => {
      expect(await cspAllowsItsStyle(await get("/owner"))).toContain("Nothing needs you");
    }));

  it("the ask page has a way back, the draft, two buttons and the erase for this contact", () =>
    signedIn(async (get, sql) => {
      seed(sql, { id: "a1", from: "Ann", contact: "ann@example.com", want: "ASK-BODY" }, "DRAFT-BODY");
      const html = await cspAllowsItsStyle(await get("/owner/ask/a1"));
      expect(html).toContain('href="/owner"');
      expect(html).toContain("ASK-BODY");
      expect(html).toContain("DRAFT-BODY");
      expect(html).toContain('value="approve"');
      expect(html).toContain('value="decline"');
      expect(html).toContain('action="/owner/erase"');
      expect(html).toContain('name="contact" value="ann@example.com"');
    }));
});
