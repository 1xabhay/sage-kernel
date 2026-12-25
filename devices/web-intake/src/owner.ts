// The owner's pages (plan C2, C5, C6, C13): a one-time setup link sets the cookie; then the list of asks by
// contact, one ask with approve and decline, per-contact erase, and log out everywhere. Every POST needs the
// session's CSRF token. A session ends after 30 days, when the owner secret changes, or on logout-all.
// ponytail: a cookie, not a passkey; Cloudflare Access or a passkey replaces this on day 2.
import { approve, askHash, sha256 } from "./db";
import { mailto, release } from "./effects";

const COOKIE = "owner";
const MAX_AGE_S = 30 * 86_400; // the cookie's Max-Age, and the server's own limit from createdAt

const ENTITY: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ENTITY[c]);

export function page(title: string, body: string, status = 200, headers: HeadersInit = {}): Response {
  return new Response(
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">` +
      `<meta name="referrer" content="no-referrer"><title>${esc(title)}</title><h1>${esc(title)}</h1>${body}`,
    {
      status,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-store",
        "content-security-policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'",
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
  if (used.rowsWritten === 0) return no(403); // one time only; rotate the secret for a new device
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

function list(sql: SqlStorage, csrf: string): Response {
  const rows = sql
    .exec("SELECT id, channel, sender, contact, body, urgency, status FROM asks ORDER BY COALESCE(contact, sender), created_at")
    .toArray();
  const groups = new Map<string, typeof rows>();
  for (const r of rows) {
    const key = String(r.contact ?? r.sender);
    groups.set(key, [...(groups.get(key) ?? []), r]);
  }
  let html = "<p>Names and addresses are what the sender claims. They are not checked.</p>";
  for (const [contact, asks] of groups) {
    html += `<h2>${esc(contact)}</h2><ul>`;
    for (const a of asks)
      html += `<li>${esc(a.urgency)}, ${esc(a.status)}: ${esc(a.channel)} that claims to be ${esc(a.sender)}: ` +
        `<a href="/owner/ask/${encodeURIComponent(String(a.id))}">${esc(a.body)}</a></li>`;
    html += `</ul><form method="post" action="/owner/erase"><input type="hidden" name="contact" value="${esc(contact)}">` +
      `<input type="hidden" name="csrf" value="${esc(csrf)}"><button>Erase everything from this contact</button></form>`;
  }
  html += `<form method="post" action="/owner/logout-all"><input type="hidden" name="csrf" value="${esc(csrf)}">` +
    "<button>Log out on every device</button></form>";
  return page("Asks", html);
}

async function askPage(sql: SqlStorage, id: string, csrf: string, ensureDraft: Drafter): Promise<Response> {
  await ensureDraft(id);
  const a = sql.exec("SELECT * FROM asks WHERE id = ?", id).toArray()[0];
  if (!a) return no(404);
  return page(
    `Ask #${id}`,
    `<p>${esc(a.channel)} that claims to be ${esc(a.sender)} (${esc(a.contact)}), ${esc(a.urgency)}, ${esc(a.status)}</p>` +
      `<h2>What they want</h2><p>${esc(a.body)}</p><h2>Draft reply</h2><pre>${esc(a.draft)}</pre>` +
      `<form method="post"><input type="hidden" name="csrf" value="${esc(csrf)}">` +
      `<input type="hidden" name="hash" value="${await askHash(a)}">` +
      `<button name="decision" value="approve">Approve and release this reply</button> ` +
      `<button name="decision" value="decline">Decline</button></form>`,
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
    return page(`Ask #${id}`, "<p>Declined. Nothing was released.</p>");
  }
  if (!approve(sql, id, "send_email", String(f.get("hash")), now) || !(await release(sql, id, "owner", now)))
    return no(409);
  sql.exec("UPDATE asks SET status = 'approved' WHERE id = ?", id);
  const link = mailto(String(a.contact ?? ""), `Re: ${String(a.body).slice(0, 80)}`, String(a.draft));
  return page(
    `Ask #${id}`,
    "<p>Approved. The reply is released to the sender's status link.</p>" +
      (link ? `<p><a href="${esc(link)}">Send it as an email yourself</a></p>` : ""),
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

export async function owner(req: Request, sql: SqlStorage, secret: string | undefined, ensureDraft: Drafter): Promise<Response> {
  const path = new URL(req.url).pathname;
  const setupMatch = path.match(/^\/owner\/setup\/([^/]+)$/);
  if (setupMatch) return req.method === "GET" ? setup(sql, decodeURIComponent(setupMatch[1]), secret) : no(405);

  const s = await session(sql, req, secret);
  if (!s) return no(401);
  const askMatch = path.match(/^\/owner\/ask\/([A-Za-z0-9_-]{1,64})$/);
  if (req.method === "GET") {
    if (path === "/owner") return list(sql, s.csrf);
    if (askMatch) return askPage(sql, askMatch[1], s.csrf, ensureDraft);
    return no(404);
  }
  if (req.method !== "POST") return no(405);
  const f = new URLSearchParams(await req.text());
  if (!(await same(f.get("csrf") ?? "", s.csrf))) return no(403);
  if (askMatch) return decideAsk(sql, askMatch[1], f);
  if (path === "/owner/erase") return erase(sql, f.get("contact") ?? "");
  if (path === "/owner/logout-all") {
    sql.exec("DELETE FROM owner_sessions");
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
