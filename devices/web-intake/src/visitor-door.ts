// The front Worker's visitor routes (plan C11, C15). It only routes, runs Turnstile siteverify once per
// session, and checks the signed session token and the message size. A post that fails any of these never
// reaches the Durable Object. The chat itself runs in the DO.
import { intake, normaliseIp, sha256, siteKey } from "./db";
import { send } from "./effects";
import { LIMITS } from "./visitor";
import { WIDGET } from "./widget";
import { esc, page } from "./owner";

export const SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify";
const SESSION_MS = 86_400_000;

// The widget runs on the owner's site, another origin. A bearer token, not a cookie: browsers block
// third-party cookies. No credentials, so any origin may call; Turnstile ties sessions to the owner's site.
const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "POST, GET, OPTIONS",
  "access-control-allow-headers": "content-type, authorization",
};
const json = (body: unknown, status = 200) => Response.json(body, { status, headers: CORS });

const b64url = (buf: ArrayBuffer) =>
  btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64url = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function hmacKey(secret: string) {
  return crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
    "verify",
  ]);
}

// `<sid>.<expires>.<hmac>`. crypto.subtle.verify compares in constant time.
export async function signSession(sid: string, secret: string, now: number): Promise<string> {
  const body = `${sid}.${now + SESSION_MS}`;
  return `${body}.${b64url(await crypto.subtle.sign("HMAC", await hmacKey(secret), new TextEncoder().encode(body)))}`;
}

export async function readSession(token: string, secret: string, now: number): Promise<string | null> {
  const [sid, exp, sig] = token.split(".");
  if (!sid || !exp || !sig || !(Number(exp) > now)) return null;
  try {
    const ok = await crypto.subtle.verify("HMAC", await hmacKey(secret), unb64url(sig), new TextEncoder().encode(`${sid}.${exp}`));
    return ok ? sid : null;
  } catch {
    return null;
  }
}

async function verifyTurnstile(env: Cloudflare.Env, token: string, secret: string, ip: string): Promise<boolean> {
  const form = new FormData();
  form.append("secret", secret);
  form.append("response", token);
  if (ip) form.append("remoteip", ip);
  try {
    const res = await send(env, SITEVERIFY, { method: "POST", body: form });
    return ((await res.json()) as { success?: boolean }).success === true;
  } catch {
    return false;
  }
}

// Reads at most `max` bytes of the body; null if it is longer. It counts the bytes as they come and stops
// reading past `max`: a chunked body has no Content-Length to trust.
async function boundedText(req: Request, max: number): Promise<string | null> {
  if (Number(req.headers.get("content-length") ?? 0) > max) return null;
  if (!req.body) return "";
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  for (let n = 0; ; ) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return new Blob(chunks).text();
}

// Room for the JSON wrapper around a 2 KB message.
const BODY_MAX = LIMITS.messageBytes + 256;

export async function visitorRoutes(req: Request, env: Cloudflare.Env): Promise<Response | null> {
  const { pathname } = new URL(req.url);
  if (req.method === "GET" && pathname === "/widget.js") {
    return new Response(WIDGET, { headers: { "content-type": "text/javascript; charset=utf-8", ...CORS } });
  }
  if (!pathname.startsWith("/visitor/")) return null;
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  const reply = pathname.startsWith("/visitor/reply/");
  if (req.method !== (reply ? "GET" : "POST")) return json({ error: "method" }, 405);

  const key = env.SAGE_INTAKE_SESSION_KEY;
  const tsSecret = env.SAGE_INTAKE_TURNSTILE_SECRET;
  if (!key || key.length < 32 || !tsSecret) return json({ error: "not set up" }, 503); // fail closed
  const ip = req.headers.get("cf-connecting-ip") ?? "";
  const now = Date.now();
  const line = async () =>
    b64url(await crypto.subtle.sign("HMAC", await hmacKey(key), new TextEncoder().encode(normaliseIp(ip))));
  if (reply) return replyPage(env, pathname.slice("/visitor/reply/".length), await line(), now);
  if (pathname !== "/visitor/session" && pathname !== "/visitor/chat") return json({ error: "not found" }, 404);
  // The chat's session is in a header: it is checked before a byte of the body is read.
  let sid: string | null = null;
  if (pathname === "/visitor/chat") {
    const auth = req.headers.get("authorization") ?? "";
    sid = auth.startsWith("Bearer ") ? await readSession(auth.slice(7), key, now) : null;
    if (!sid) return json({ error: "no session" }, 401);
  }
  const raw = await boundedText(req, BODY_MAX);
  if (raw === null) return json({ error: "too long" }, 413);
  let body: { token?: unknown; text?: unknown };
  try {
    body = JSON.parse(raw);
  } catch {
    return json({ error: "bad json" }, 400);
  }
  const box = intake(env);

  if (sid === null) { // /visitor/session
    if (typeof body.token !== "string" || !body.token) return json({ error: "no token" }, 400);
    if (!(await verifyTurnstile(env, body.token, tsSecret, ip))) return json({ error: "turnstile" }, 403);
    const opened = await box.openSession(await line(), now);
    if (!opened) return json({ error: "too many sessions today" }, 429);
    return json({ session: await signSession(opened, key, now) });
  }

  if (typeof body.text !== "string" || !body.text.trim()) return json({ error: "no text" }, 400);
  if (new TextEncoder().encode(body.text).byteLength > LIMITS.messageBytes) return json({ error: "too long" }, 413);
  const origin = new URL(req.url).origin;
  const turn = await box.chat(sid, body.text, now, origin, await siteKey(key, ip));
  // The return link goes out once, on the turn that stored the ask.
  return json(turn.link ? { reply: turn.reply, link: `${origin}/visitor/reply/${turn.link}` } : { reply: turn.reply }, turn.status);
}

// GET /visitor/reply/<token>: the ask's status, and the reply once the owner approved. An unknown token is a
// bare 404. The line's cap is taken first, so guessing tokens costs the guesser's day.
async function replyPage(env: Cloudflare.Env, token: string, line: string, now: number): Promise<Response> {
  const none = () => new Response(null, { status: 404, headers: { "cache-control": "no-store" } });
  if (!/^[0-9a-f]{32}$/.test(token)) return none();
  const s = await intake(env).replyStatus(await sha256(token), line, now);
  if (s === null) return new Response(null, { status: 429, headers: { "cache-control": "no-store" } });
  if (!s) return none();
  const name = env.SAGE_INTAKE_OWNER_NAME?.trim().slice(0, 80) || "the owner";
  const Name = name[0].toUpperCase() + name.slice(1);
  return page(
    `Your message to ${name}`,
    s.reply !== undefined
      ? `<p>${esc(Name)} replied:</p><div class="box">${esc(s.reply)}</div>`
      : `<p>${esc(Name)} ${s.status === "declined" ? "can't help with this one." : "has not replied yet."}</p>`,
  );
}
