// Web Push straight to the owner's phone (replaces ntfy.sh: live, its free plan answered the Worker 429 code
// 42908, a quota shared by Workers). The push is empty: VAPID auth only, no payload, so no visitor text
// leaves. The service worker shows a fixed "Urgent ask" and opens /owner.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { addAsk, migrate } from "../src/db";
import { URGENT_PUSHES_PER_DAY, pushUrgent } from "../src/notify";
import { DEVICE_TRIES_PER_DAY, owner } from "../src/owner";
import { BASE, PHONE } from "./helpers";

afterEach(() => vi.restoreAllMocks());

const SECRET = "secret-push-for-tests-only-".padEnd(40, "p");
const b64u = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const jwk = JSON.parse(env.SAGE_INTAKE_VAPID_PRIVATE!) as JsonWebKey;
// The public key as the browser wants it: the uncompressed point 0x04 || x || y, base64url.
const PUBLIC = btoa(String.fromCharCode(4, ...b64u(jwk.x!), ...b64u(jwk.y!)))
  .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

let n = 0;
const box = () => env.INTAKE.get(env.INTAKE.idFromName(`push-${++n}`));
const subs = (sql: SqlStorage) => sql.exec("SELECT endpoint FROM push_subs ORDER BY endpoint").toArray().map((r) => String(r.endpoint));

// Every outbound request, answered with `status`.
function phones(status = 201) {
  const reqs: Request[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    reqs.push(new Request(input as RequestInfo, init));
    return new Response(null, { status });
  });
  return reqs;
}

describe("the urgent push", () => {
  it("is an empty POST to each phone with a VAPID JWT that verifies with the public key", () =>
    runInDurableObject(box(), async (_o, { storage: { sql } }) => {
      sql.exec("INSERT INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
      const reqs = phones();
      const now = Date.now();
      await pushUrgent(sql, env, BASE, "a1", now);
      expect(reqs).toHaveLength(1);
      const r = reqs[0];
      expect([r.method, r.url]).toEqual(["POST", PHONE]);
      expect(await r.text()).toBe(""); // no payload: nothing of the ask leaves
      expect(r.headers.get("urgency")).toBe("high");
      expect(Number(r.headers.get("ttl"))).toBeGreaterThan(0);
      const m = (r.headers.get("authorization") ?? "").match(/^vapid t=([\w-]+\.[\w-]+)\.([\w-]+), k=([\w-]+)$/);
      expect(m, r.headers.get("authorization") ?? "").toBeTruthy();
      const [, signed, sig, k] = m!;
      expect(k).toBe(PUBLIC);
      const key = await crypto.subtle.importKey("raw", b64u(k), { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
      const ok = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, b64u(sig), new TextEncoder().encode(signed));
      expect(ok).toBe(true);
      const [head, claims] = signed.split(".").map((p) => JSON.parse(new TextDecoder().decode(b64u(p))));
      expect(head).toEqual({ typ: "JWT", alg: "ES256" });
      expect(claims.aud).toBe("https://web.push.apple.com");
      expect(claims.sub).toBe(BASE);
      expect(claims.exp * 1000).toBeGreaterThan(now);
      expect(claims.exp * 1000).toBeLessThanOrEqual(now + 24 * 3_600_000);
    }));

  it("sends nothing with no phone, or with no VAPID key", () =>
    runInDurableObject(box(), async (_o, { storage: { sql } }) => {
      const reqs = phones();
      await pushUrgent(sql, env, BASE, "a1", Date.now());
      sql.exec("INSERT INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
      await pushUrgent(sql, { ...env, SAGE_INTAKE_VAPID_PRIVATE: undefined }, BASE, "a2", Date.now());
      expect(reqs).toHaveLength(0);
    }));

  it("a 404 or 410 from the push service removes that phone; a 500 keeps it", () =>
    runInDurableObject(box(), async (_o, { storage: { sql } }) => {
      const now = Date.now();
      sql.exec("INSERT INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
      vi.spyOn(console, "warn").mockImplementation(() => {});
      phones(500);
      await pushUrgent(sql, env, BASE, "b1", now);
      expect(subs(sql)).toEqual([PHONE]);
      for (const status of [404, 410]) {
        sql.exec("INSERT OR IGNORE INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
        vi.restoreAllMocks();
        phones(status);
        await pushUrgent(sql, env, BASE, `b${status}`, now);
        expect(subs(sql), String(status)).toEqual([]);
      }
    }));

  it(`one push per ask, and ${URGENT_PUSHES_PER_DAY} a day in all`, () =>
    runInDurableObject(box(), async (_o, { storage: { sql } }) => {
      sql.exec("INSERT INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
      const reqs = phones();
      const now = Date.now();
      await pushUrgent(sql, env, BASE, "same", now);
      await pushUrgent(sql, env, BASE, "same", now);
      expect(reqs).toHaveLength(1);
      for (let i = 0; i < 30; i++) await pushUrgent(sql, env, BASE, `c${i}`, now);
      expect(reqs).toHaveLength(URGENT_PUSHES_PER_DAY);
    }));
});

// The owner's pages, called straight in their own object, signed in through the one-time setup link.
async function signedIn(fn: (call: (path: string, init?: RequestInit) => Promise<Response>, sql: SqlStorage, s: { cookie: string; csrf: string }) => Promise<void>) {
  await runInDurableObject(box(), async (_o, state) => {
    const sql = state.storage.sql;
    migrate(sql);
    const raw = (path: string, init: RequestInit = {}) => owner(new Request(BASE + path, init), sql, SECRET, async () => {}, env);
    const cookie = ((await raw(`/owner/setup/${SECRET}`)).headers.get("set-cookie") ?? "").split(";")[0];
    const csrf = (await (await raw("/owner", { headers: { cookie } })).text()).match(/name="csrf" value="([^"]*)"/)![1];
    await fn(raw, sql, { cookie, csrf });
  });
}
const form = (fields: Record<string, string>, cookie?: string): RequestInit => ({
  method: "POST",
  headers: { "content-type": "application/x-www-form-urlencoded", ...(cookie ? { cookie } : {}) },
  body: new URLSearchParams(fields).toString(),
});

describe("turning on phone alerts", () => {
  it("the list loads the alerts script, with script-src 'self' only there, and keeps default-src 'none'", () =>
    signedIn(async (call, sql, { cookie }) => {
      const list = await call("/owner", { headers: { cookie } });
      const html = await list.text();
      const csp = list.headers.get("content-security-policy") ?? "";
      expect(csp).toContain("default-src 'none'");
      for (const d of ["script-src 'self'", "worker-src 'self'", "manifest-src 'self'"]) expect(csp).toContain(d);
      expect(csp).not.toContain("connect-src"); // the script posts a normal form, it makes no network call
      expect(html).toContain('<script src="/owner/app.js" defer></script>');
      expect(html).toContain(`data-key="${PUBLIC}"`);
      expect(html).toContain("Turn on phone alerts");
      expect(html).toContain("Send a test alert");
      expect(html).toContain('rel="manifest" href="/owner/manifest.webmanifest"');
      addAsk(sql, { id: "s1", door: "visitor", from: "Ann", want: "a call", urgency: "normal", createdAt: 0 });
      const ask = await call("/owner/ask/s1", { headers: { cookie } });
      expect(ask.status).toBe(200);
      expect(ask.headers.get("content-security-policy")).not.toContain("script-src");
    }));

  it("subscribe needs a session and the CSRF token, and takes only a push service's https endpoint", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      const sub = (endpoint: string, c = csrf, ck = cookie) =>
        call("/owner/push/subscribe", form({ csrf: c, endpoint }, ck));
      expect((await sub(PHONE, csrf, "")).status).toBe(401); // no cookie
      expect((await sub(PHONE, "wrong")).status).toBe(403);
      for (const bad of ["https://evil.example/push", "https://web.push.apple.com.evil.example/x", "http://web.push.apple.com/x",
        "https://u@web.push.apple.com/x", "not a url", `https://web.push.apple.com/${"x".repeat(2100)}`])
        expect((await sub(bad)).status, bad).toBe(400);
      expect(subs(sql)).toEqual([]);
      const good = ["https://fcm.googleapis.com/fcm/send/abc", "https://updates.push.services.mozilla.com/wpush/v2/abc",
        "https://wns2-bn3p.notify.windows.com/w/?token=abc", PHONE];
      for (const e of good) expect((await sub(e)).status, e).toBe(200);
      expect((await sub(PHONE)).status).toBe(200); // the same phone again: still one row
      expect(subs(sql)).toEqual([...good].sort());
    }));

  it("keeps the 5 newest phones", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      for (let i = 0; i < 7; i++) {
        await call("/owner/push/subscribe", form({ csrf, endpoint: `${PHONE}-${i}` }, cookie));
        sql.exec("UPDATE push_subs SET createdAt = ? WHERE endpoint = ?", i, `${PHONE}-${i}`);
      }
      expect(subs(sql)).toEqual([2, 3, 4, 5, 6].map((i) => `${PHONE}-${i}`));
    }));

  it("Send a test alert pushes every phone, with the CSRF token", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      sql.exec("INSERT INTO push_subs (endpoint, createdAt) VALUES (?, 0), (?, 0)", PHONE, `${PHONE}-2`);
      const reqs = phones();
      expect((await call("/owner/push/test", form({ csrf: "wrong" }, cookie))).status).toBe(403);
      expect(reqs).toHaveLength(0);
      const res = await call("/owner/push/test", form({ csrf }, cookie));
      expect(res.status).toBe(200);
      expect(await res.text()).toContain("Sent to 2");
      expect(reqs.map((r) => r.url).sort()).toEqual([PHONE, `${PHONE}-2`]);
    }));

  it("serves the service worker, the page script, the manifest and its icon without a session", () =>
    signedIn(async (call) => {
      const sw = await call("/owner/sw.js");
      expect(sw.headers.get("content-type")).toContain("javascript");
      const swText = await sw.text();
      expect(swText).toContain('showNotification("Urgent ask"');
      expect(swText).toContain('openWindow("/owner")');
      const app = await call("/owner/app.js");
      expect(app.headers.get("content-type")).toContain("javascript");
      expect(await app.text()).toContain('register("/owner/sw.js", { scope: "/owner/" })');
      const man = await call("/owner/manifest.webmanifest");
      expect(man.headers.get("content-type")).toContain("manifest+json");
      const m = (await man.json()) as { name: string; display: string; start_url: string; icons: { src: string }[] };
      expect([m.name, m.display, m.start_url]).toEqual(["Sage", "standalone", "/owner"]);
      const icon = await call(m.icons[0].src);
      expect(icon.headers.get("content-type")).toBe("image/png");
      expect([...new Uint8Array(await icon.arrayBuffer()).slice(1, 4)]).toEqual([0x50, 0x4e, 0x47]); // "PNG"
    }));
});

// A Home Screen app on iPhone has its own cookies, and the setup link works once: a signed-in device makes a
// short code; the new device types it on the sign-in page.
describe("sign in another device", () => {
  const code = (html: string) => html.match(/<p class="code">([A-Z0-9-]+)<\/p>/)?.[1] ?? "";

  it("a signed-out /owner shows the sign-in form, with 401", () =>
    signedIn(async (call) => {
      const res = await call("/owner");
      expect(res.status).toBe(401);
      expect(await res.text()).toContain('action="/owner/device"');
    }));

  it("a code signs in one device once; the new session works; a second use and a wrong code get 403", () =>
    signedIn(async (call, _sql, { cookie, csrf }) => {
      expect((await call("/owner/device/new", form({ csrf: "wrong" }, cookie))).status).toBe(403);
      expect((await call("/owner/device/new", form({ csrf }))).status).toBe(401);
      const c = code(await (await call("/owner/device/new", form({ csrf }, cookie))).text());
      expect(c).toMatch(/^[A-Z0-9]{5}-[A-Z0-9]{5}$/);
      expect((await call("/owner/device", form({ code: "AAAAA-AAAAA" }))).status).toBe(403);
      const res = await call("/owner/device", form({ code: c.toLowerCase().replace("-", " ") }));
      expect(res.status).toBe(303);
      const set = res.headers.get("set-cookie") ?? "";
      for (const attr of ["HttpOnly", "Secure", "SameSite=Strict", "Path=/owner", "Max-Age=2592000"]) expect(set).toContain(attr);
      expect((await call("/owner", { headers: { cookie: set.split(";")[0] } })).status).toBe(200);
      expect((await call("/owner/device", form({ code: c }))).status).toBe(403);
    }));

  it("a code expires after 10 minutes, and logout-all ends unused codes", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      const c1 = code(await (await call("/owner/device/new", form({ csrf }, cookie))).text());
      sql.exec("UPDATE device_links SET expiresAt = ?", Date.now() - 1);
      expect((await call("/owner/device", form({ code: c1 }))).status).toBe(403);
      const c2 = code(await (await call("/owner/device/new", form({ csrf }, cookie))).text());
      await call("/owner/logout-all", form({ csrf }, cookie));
      expect((await call("/owner/device", form({ code: c2 }))).status).toBe(403);
    }));

  // Review: one global cap let anyone lock the owner out. Failures count per line (and per IPv6 /48); a guess
  // with no live code costs nothing; a capped line does not stop the owner's right code from another line.
  it("failed guesses are capped per line, and never block the owner's correct code from another line", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      const guess = (code: string, ip: string) =>
        call("/owner/device", { ...form({ code }), headers: { ...form({}).headers, "cf-connecting-ip": ip } });
      const tries = () => Number(sql.exec("SELECT COALESCE(SUM(n), 0) AS n FROM caps WHERE key LIKE 'device-try:%'").one().n);
      for (let i = 0; i < 30; i++) expect((await guess("AAAAA-AAAAA", "203.0.113.9")).status).toBe(403);
      expect(tries()).toBe(0); // no live code: refused without spending the cap
      const c = code(await (await call("/owner/device/new", form({ csrf }, cookie))).text());
      const statuses = [];
      for (let i = 0; i < 30; i++) statuses.push((await guess("AAAAA-AAAAA", "203.0.113.9")).status);
      expect(statuses.filter((x) => x === 403)).toHaveLength(DEVICE_TRIES_PER_DAY);
      expect(statuses.filter((x) => x === 429)).toHaveLength(30 - DEVICE_TRIES_PER_DAY);
      expect((await guess(c, "203.0.113.9")).status).toBe(429); // the capped line gets no more guesses
      // Rotating inside one /64, then across one /48, is still one line, then one site.
      for (let i = 0; i < 30; i++) await guess("AAAAA-AAAAA", `2001:db8:1:${i.toString(16)}::${i + 1}`);
      expect((await guess("AAAAA-AAAAA", "2001:db8:1:ff::1")).status).toBe(429);
      expect((await guess(c, "198.51.100.7")).status).toBe(303); // the owner, on another line
    }));

  it("a code made under an old owner secret does not sign in after the secret changes", () =>
    signedIn(async (call, sql, { cookie, csrf }) => {
      const c = code(await (await call("/owner/device/new", form({ csrf }, cookie))).text());
      const other = "secret-new-for-tests-only-".padEnd(40, "n");
      const res = await owner(new Request(BASE + "/owner/device", form({ code: c })), sql, other, async () => {}, env);
      expect(res.status).toBe(403);
    }));
});
