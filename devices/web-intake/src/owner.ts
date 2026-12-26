// The owner's pages (plan C2, C5, C6, C13): a one-time setup link sets the cookie; then the list of asks by
// contact, one ask with approve and decline, per-contact erase, and log out everywhere. Every POST needs the
// session's CSRF token. A session ends after 30 days, when the owner secret changes, or on logout-all.
// A signed-in device can make a one-time code to sign in another (an iPhone Home Screen app has its own
// cookies), and turn on phone alerts (Web Push, notify.ts).
// ponytail: a cookie, not a passkey; Cloudflare Access or a passkey replaces this on day 2.
import { approve, askHash, normaliseIp, sha256, site48, take, utcDay } from "./db";
import { mailto, pushHost, release } from "./effects";
import { PHONES, pushAll, vapidPublic } from "./notify";
import { phoneAsset } from "./phone";

const COOKIE = "owner";
const MAX_AGE_S = 30 * 86_400; // the cookie's Max-Age, and the server's own limit from createdAt

const ENTITY: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ENTITY[c]);

// One small style for every page, allowed by its hash alone (owner.test checks the hash against the CSS).
const STYLE =
  "body{font:17px/1.5 -apple-system,system-ui,sans-serif;max-width:36rem;margin:0 auto;padding:1rem;color:#1d1d1f;background:#f5f5f7}" +
  "h1{font-size:1.6rem;margin:.5rem 0}h2{font-size:1rem;color:#6e6e73;margin:1.5rem 0 .5rem}" +
  "a{color:inherit}.card{display:block;text-decoration:none;background:#fff;border-radius:12px;padding:.8rem 1rem;margin:.5rem 0}" +
  ".card p,.box p{margin:.25rem 0}.meta,.note{color:#6e6e73;font-size:.85rem}" +
  ".pill{display:inline-block;font-size:.75rem;font-weight:600;border-radius:99px;padding:0 .5rem;margin-left:.4rem;background:#e8e8ed}" +
  ".urgent{background:#ff3b30;color:#fff}.box{background:#fff;border-radius:12px;padding:.8rem 1rem;white-space:pre-wrap;overflow-wrap:anywhere}" +
  "button{font:inherit;border:0;border-radius:12px;padding:.8rem;width:100%;margin:.3rem 0;background:#e8e8ed}" +
  ".go{background:#0071e3;color:#fff;font-weight:600}.quiet{background:none;color:#d70015;font-size:.85rem}" +
  ".back{text-decoration:none;color:#0071e3}footer{margin-top:2rem}" +
  "a.go{display:block;text-align:center;text-decoration:none;border-radius:12px;padding:.8rem;margin:.3rem 0}" +
  "input,textarea{font:inherit;width:100%;box-sizing:border-box;padding:.8rem;border:1px solid #d2d2d7;border-radius:12px}" +
  ".code{font-size:1.6rem;font-weight:600;letter-spacing:.15em;text-align:center}";
const STYLE_HASH = "sha256-JjFdMqu1eHvbbLq0wpfzsrEYiU+Uqa1fGHAhUEfoGx0=";
const CSP = `default-src 'none'; style-src '${STYLE_HASH}'; form-action 'self'; frame-ancestors 'none'`;
// Only the list runs a script, its own (the phone alerts button), and links the Home Screen app's manifest.
const APP_CSP = `${CSP}; script-src 'self'; worker-src 'self'; manifest-src 'self'; img-src 'self'`;
const APP_HEAD = '<link rel="manifest" href="/owner/manifest.webmanifest"><link rel="apple-touch-icon" href="/owner/icon.png">';

export function page(title: string, body: string, status = 200, headers: HeadersInit = {}, head = ""): Response {
  return new Response(
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">` +
      `<meta name="referrer" content="no-referrer"><title>${esc(title)}</title><style>${STYLE}</style>${head}` +
      `<h1>${esc(title)}</h1>${body}`,
    {
      status,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-store",
        "content-security-policy": CSP,
        ...headers,
      },
    },
  );
}
const no = (status: number) => new Response(null, { status, headers: { "cache-control": "no-store" } });

function token(): string {
  const b = crypto.getRandomValues(new Uint8Array(32));
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function same(a: string, b: string): Promise<boolean> {
  const [x, y] = await Promise.all([a, b].map((s) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))));
  return crypto.subtle.timingSafeEqual(x, y);
}

function cookieValue(req: Request): string | null {
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === COOKIE) return v.join("=");
  }
  return null;
}

// The session of this cookie, if it was made with the current secret and is under 30 days old. Sessions that
// fail either test are deleted on the way.
async function session(sql: SqlStorage, req: Request, secret: string | undefined): Promise<{ csrf: string } | null> {
  const t = cookieValue(req);
  if (!t || !secret) return null;
  sql.exec(
    "DELETE FROM owner_sessions WHERE secretHash != ? OR createdAt < ?",
    await sha256(secret), Date.now() - MAX_AGE_S * 1000,
  );
  const row = sql.exec("SELECT csrf FROM owner_sessions WHERE tokenHash = ?", await sha256(t)).toArray()[0];
  return row ? { csrf: String(row.csrf) } : null;
}

async function setup(sql: SqlStorage, given: string, secret: string | undefined): Promise<Response> {
  if (!secret || secret.length < 32) return no(503); // fails closed with no or a short secret
  if (!(await same(given, secret))) return no(403);
  const used = sql.exec("INSERT OR IGNORE INTO setup_used (secretHash) VALUES (?)", await sha256(secret));
  if (used.rowsWritten === 0) return no(403); // one time only; a signed-in device signs in the next (code)
  return signIn(sql, secret);
}

async function signIn(sql: SqlStorage, secret: string): Promise<Response> {
  const t = token();
  sql.exec(
    "INSERT INTO owner_sessions (tokenHash, csrf, createdAt, secretHash) VALUES (?, ?, ?, ?)",
    await sha256(t), token(), Date.now(), await sha256(secret),
  );
  return new Response(null, {
    status: 303,
    headers: {
      location: "/owner",
      "set-cookie": `${COOKIE}=${t}; HttpOnly; Secure; SameSite=Strict; Path=/owner; Max-Age=${MAX_AGE_S}`,
      "cache-control": "no-store",
    },
  });
}

// Sign in another device: a code of 10 characters (about 49 bits), for one use in 10 minutes, made under the
// current secret; only its hash is kept. Wrong guesses are capped per line and per IPv6 /48, never for all:
// a capped line cannot lock the owner out, and a guess while no code is live costs nothing.
const CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
const CODE_MS = 10 * 60_000;
export const DEVICE_TRIES_PER_DAY = 20; // wrong guesses per line, and per /48, each UTC day
const normCode = (c: string) => c.toUpperCase().replace(/[^A-Z0-9]/g, "");

async function newCode(sql: SqlStorage, secret: string): Promise<Response> {
  const c = [...crypto.getRandomValues(new Uint32Array(10))].map((n) => CODE_CHARS[n % CODE_CHARS.length]).join("");
  const now = Date.now();
  sql.exec("DELETE FROM device_links WHERE expiresAt < ?", now);
  sql.exec("INSERT INTO device_links VALUES (?, ?, ?)", await sha256(c), now + CODE_MS, await sha256(secret));
  return page(
    "Sign in another device",
    `<p class="code">${c.slice(0, 5)}-${c.slice(5)}</p>` +
      "<p>On the other device, open Sage (on iPhone, from the Home Screen) and type this code. It works once, " +
      'for 10 minutes.</p><a class="back" href="/owner">‹ All asks</a>',
  );
}

async function useCode(sql: SqlStorage, code: string, secret: string | undefined, ip: string): Promise<Response> {
  if (!secret || secret.length < 32) return no(503);
  const [codeHash, secretHash] = [await sha256(normCode(code)), await sha256(secret)];
  // From here to the end it is one synchronous step of the DO: the check, the use and the count.
  const now = Date.now();
  const live = "FROM device_links WHERE expiresAt >= ? AND secretHash = ?";
  if (!sql.exec(`SELECT 1 ${live}`, now, secretHash).toArray().length) return no(403); // no live code: not counted
  const line = normaliseIp(ip);
  const keys = [line, site48(line)].filter(Boolean).map((k) => `device-try:${k}`);
  const day = utcDay(now);
  const spent = (k: string) => Number(sql.exec("SELECT n FROM caps WHERE day = ? AND key = ?", day, k).toArray()[0]?.n ?? 0);
  if (keys.some((k) => spent(k) >= DEVICE_TRIES_PER_DAY)) return no(429);
  if (sql.exec(`DELETE ${live} AND codeHash = ?`, now, secretHash, codeHash).rowsWritten === 1) return signIn(sql, secret);
  for (const k of keys) take(sql, k, now, DEVICE_TRIES_PER_DAY);
  return no(403);
}

const signInPage = () =>
  page(
    "Sign in",
    "<p>On a device where you are signed in, tap Sign in another device. Type the code here.</p>" +
      '<form method="post" action="/owner/device"><input name="code" autocomplete="one-time-code" ' +
      'autocapitalize="characters" required><button class="go">Sign in</button></form>',
    401,
  );

// The owner's phones: only an https endpoint on a known push service, at most PHONES (the newest).
function subscribe(sql: SqlStorage, endpoint: string): Response {
  let u: URL;
  try {
    u = new URL(endpoint);
  } catch {
    return no(400);
  }
  if (endpoint.length > 2048 || u.protocol !== "https:" || u.username || u.password || !pushHost(u.hostname)) return no(400);
  sql.exec("INSERT OR REPLACE INTO push_subs (endpoint, createdAt) VALUES (?, ?)", endpoint, Date.now());
  sql.exec("DELETE FROM push_subs WHERE endpoint NOT IN (SELECT endpoint FROM push_subs ORDER BY createdAt DESC LIMIT ?)", PHONES);
  return page("Phone alerts are on", '<p>This device gets a push for each urgent ask.</p><a class="back" href="/owner">‹ All asks</a>');
}

function alerts(csrf: string, key: string | null): string {
  const button = key
    ? `<form method="post" action="/owner/push/subscribe" id="alerts" data-key="${esc(key)}">${csrfField(csrf)}` +
      '<input type="hidden" name="endpoint"><button type="button" class="go">Turn on phone alerts</button></form>' +
      '<p class="note" id="alerts-note">On iPhone: Share, Add to Home Screen, then open Sage from the Home Screen.</p>' +
      '<script src="/owner/app.js" defer></script>'
    : '<p class="note">Phone alerts are off: set SAGE_INTAKE_VAPID_PRIVATE.</p>';
  return `<h2>Phone alerts</h2>${button}` +
    `<form method="post" action="/owner/push/test">${csrfField(csrf)}<button>Send a test alert</button></form>` +
    `<form method="post" action="/owner/device/new">${csrfField(csrf)}<button>Sign in another device</button></form>`;
}

const VIA: Record<string, string> = { agent: "via an agent", visitor: "via the website chat" };
const via = (channel: unknown) => VIA[String(channel)] ?? `via ${esc(channel)}`;
function ago(then: unknown, now = Date.now()): string {
  const min = Math.floor((now - Number(then)) / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  return min < 1440 ? `${Math.floor(min / 60)} h ago` : `${Math.floor(min / 1440)} d ago`;
}
const urgentPill = (u: unknown) => (u === "urgent" ? '<span class="pill urgent">Urgent</span>' : "");
const csrfField = (csrf: string) => `<input type="hidden" name="csrf" value="${esc(csrf)}">`;
const preview = (s: unknown) => { const t = String(s ?? ""); return t.length > 140 ? `${t.slice(0, 140)}…` : t; };

function card(a: Record<string, SqlStorageValue>): string {
  const done = a.status === "open" ? "" : `<span class="pill">${esc(a.status)}</span>`;
  return `<a class="card" href="/owner/ask/${encodeURIComponent(String(a.id))}"><p><b>${esc(a.sender)}</b>` +
    `${urgentPill(a.urgency)}${done}</p><p>${esc(preview(a.body))}</p>` +
    `<p class="meta">${via(a.channel)} · ${ago(a.created_at)}</p></a>`;
}

function list(sql: SqlStorage, csrf: string, key: string | null): Response {
  const rows = sql
    .exec("SELECT id, channel, sender, body, urgency, spam, status, created_at FROM asks " +
      "ORDER BY urgency = 'urgent' DESC, created_at DESC")
    .toArray();
  // Open spam waits, closed, at the bottom: never deleted, never in "Needs you" (evals/spam).
  const spam = rows.filter((r) => r.status === "open" && r.spam === 1);
  const open = rows.filter((r) => r.status === "open" && r.spam !== 1);
  const done = rows.filter((r) => r.status !== "open");
  let html = '<p class="note">Unverified: names and addresses are what each sender says.</p><h2>Needs you</h2>' +
    (open.length ? open.map(card).join("") : '<p class="note">Nothing needs you right now.</p>');
  if (done.length) html += `<h2>Done</h2>${done.map(card).join("")}`;
  if (spam.length) html += `<details><summary>Probably spam (${spam.length})</summary>${spam.map(card).join("")}</details>`;
  html += alerts(csrf, key);
  html += `<footer><form method="post" action="/owner/logout-all">${csrfField(csrf)}` +
    '<button class="quiet">Log out on every device</button></form></footer>';
  return page("Asks", html, 200, { "content-security-policy": APP_CSP }, APP_HEAD);
}

async function askPage(sql: SqlStorage, id: string, csrf: string, ensureDraft: Drafter): Promise<Response> {
  await ensureDraft(id);
  const a = sql.exec("SELECT * FROM asks WHERE id = ?", id).toArray()[0];
  if (!a) return no(404);
  const who = String(a.contact ?? a.sender);
  // Open: the draft is a plain textarea in the form, so the owner edits it before approving (no script).
  const draft = a.status === "open" && a.draft
    ? `<form method="post">${csrfField(csrf)}<input type="hidden" name="hash" value="${await askHash(a)}">` +
      `<textarea name="draft" rows="8" maxlength="4000" aria-label="Reply">${esc(a.draft)}</textarea>` +
      '<button class="go" name="decision" value="approve">Approve and send this reply</button>' +
      '<button name="decision" value="decline">Decline</button></form>'
    : `<div class="box">${esc(a.draft) || "No draft yet."}</div>` +
      (a.status === "open" ? "" : `<p class="note">You ${a.status === "approved" ? "approved" : "declined"} this ask.</p>`);
  return page(
    String(a.sender),
    `<a class="back" href="/owner">‹ All asks</a>` +
      `<p class="meta">${urgentPill(a.urgency)} ${via(a.channel)} · ${ago(a.created_at)} · ${esc(a.contact ?? "no contact given")} (unverified)</p>` +
      `<h2>What they want</h2><div class="box">${esc(a.body)}</div>` +
      `<h2>Sage's draft reply</h2>${draft}` +
      `<footer><form method="post" action="/owner/erase">${csrfField(csrf)}` +
      `<input type="hidden" name="contact" value="${esc(who)}">` +
      `<button class="quiet">Erase everything from ${esc(who)}</button></form></footer>`,
  );
}

async function decideAsk(sql: SqlStorage, id: string, f: URLSearchParams): Promise<Response> {
  const a = sql.exec("SELECT * FROM asks WHERE id = ?", id).toArray()[0];
  if (!a) return no(404);
  const decision = f.get("decision");
  if (decision !== "approve" && decision !== "decline") return no(400);
  // The hash of what the owner saw: a visitor turn since the page loaded changes it.
  if (a.status !== "open" || f.get("hash") !== (await askHash(a))) return no(409);
  if (decision === "approve" && !a.draft) return no(409); // nothing drafted yet: open the ask first
  const now = Date.now();
  if (decision === "decline") {
    sql.exec("UPDATE asks SET status = 'declined' WHERE id = ?", id);
    return page("Declined", '<p>Nothing was sent.</p><a class="back" href="/owner">‹ All asks</a>');
  }
  // The owner's edit of the draft, if the form sent one, is what goes out. The approval holds its hash.
  const edited = f.get("draft")?.replace(/\r\n/g, "\n").trim().slice(0, 4000);
  if (edited === "") return no(400);
  if (edited !== undefined) {
    sql.exec("UPDATE asks SET draft = ? WHERE id = ?", edited, id);
    a.draft = edited;
  }
  if (!approve(sql, id, "send_email", await askHash(a), now) || !(await release(sql, id, "owner", now)))
    return no(409);
  sql.exec("UPDATE asks SET status = 'approved' WHERE id = ?", id);
  // The owner sends it from their own mail app and address, so the answer comes straight back to them.
  // mailto() gives null for anything but a plain address: then the return link is the only way.
  const link = mailto(String(a.contact ?? ""), `Re: ${String(a.body).slice(0, 80)}`, `${a.draft}\n\nSage drafted this; I approved it.`);
  return page(
    "Approved",
    (link
      ? `<a class="go" href="${esc(link)}">Send the reply from your mail app</a>` +
        `<p class="note">It opens your mail app with the reply to ${esc(a.contact)} filled in. Tap Send there. They can read it at their link too.</p>`
      : "<p>They gave no email address. They can read it at their link.</p>") +
      '<a class="back" href="/owner">‹ All asks</a>',
  );
}

function erase(sql: SqlStorage, contact: string): Response {
  const ids = sql.exec("SELECT id FROM asks WHERE COALESCE(contact, sender) = ?", contact).toArray().map((r) => r.id);
  // The visitor's chat and session go too, so a later turn gets 401 and cannot put the ask back.
  for (const id of ids) {
    sql.exec("DELETE FROM messages WHERE sid IN (SELECT sid FROM visitor_sessions WHERE ask_id = ?)", id);
    sql.exec("DELETE FROM visitor_sessions WHERE ask_id = ?", id);
    sql.exec("DELETE FROM approvals WHERE askId = ?", id);
    sql.exec("DELETE FROM outbox WHERE askId = ?", id);
    sql.exec("DELETE FROM asks WHERE id = ?", id);
  }
  return new Response(null, { status: 303, headers: { location: "/owner" } });
}

// Writes the ask's draft if it has none (the Intake object's model call). Only a signed-in GET of the ask
// page calls it, so no visitor or agent can spend the model on drafts.
export type Drafter = (askId: string) => Promise<void>;

// env: the VAPID key for phone alerts (absent in tests that do not need them).
export async function owner(
  req: Request, sql: SqlStorage, secret: string | undefined, ensureDraft: Drafter,
  env: { SAGE_INTAKE_VAPID_PRIVATE?: string } = {},
): Promise<Response> {
  const url = new URL(req.url);
  const path = url.pathname;
  const setupMatch = path.match(/^\/owner\/setup\/([^/]+)$/);
  if (setupMatch) return req.method === "GET" ? setup(sql, decodeURIComponent(setupMatch[1]), secret) : no(405);
  const asset = phoneAsset(path);
  if (asset) return req.method === "GET" ? asset : no(405);
  if (path === "/owner/device" && req.method === "POST")
    return useCode(sql, new URLSearchParams(await req.text()).get("code") ?? "", secret, req.headers.get("cf-connecting-ip") ?? "unknown");

  const s = await session(sql, req, secret);
  if (!s) return path === "/owner" && req.method === "GET" ? signInPage() : no(401);
  const askMatch = path.match(/^\/owner\/ask\/([A-Za-z0-9_-]{1,64})$/);
  if (req.method === "GET") {
    if (path === "/owner") return list(sql, s.csrf, vapidPublic(env));
    if (askMatch) return askPage(sql, askMatch[1], s.csrf, ensureDraft);
    return no(404);
  }
  if (req.method !== "POST") return no(405);
  const f = new URLSearchParams(await req.text());
  if (!(await same(f.get("csrf") ?? "", s.csrf))) return no(403);
  if (askMatch) return decideAsk(sql, askMatch[1], f);
  if (path === "/owner/erase") return erase(sql, f.get("contact") ?? "");
  if (path === "/owner/push/subscribe") return subscribe(sql, f.get("endpoint") ?? "");
  if (path === "/owner/push/test") {
    const n = take(sql, "push:test", Date.now(), 20) ? await pushAll(sql, env, url.origin) : 0;
    return page("Test alert", `<p>Sent to ${n} of your devices.</p><a class="back" href="/owner">‹ All asks</a>`);
  }
  if (path === "/owner/device/new" && secret) return newCode(sql, secret);
  if (path === "/owner/logout-all") {
    sql.exec("DELETE FROM owner_sessions");
    sql.exec("DELETE FROM device_links");
    return new Response(null, {
      status: 303,
      headers: {
        location: "/owner",
        "set-cookie": `${COOKIE}=; HttpOnly; Secure; SameSite=Strict; Path=/owner; Max-Age=0`,
        "cache-control": "no-store",
      },
    });
  }
  return no(404);
}
