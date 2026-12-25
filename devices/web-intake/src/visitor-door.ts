// The front Worker's visitor routes (plan C11, C15). It only routes, runs Turnstile siteverify once per
// session, and checks the signed session token and the message size. A post that fails any of these never
// reaches the Durable Object. The chat itself runs in the DO.
import { intake, normaliseIp } from "./db";
import { send } from "./effects";
import { LIMITS } from "./visitor";
import { WIDGET } from "./widget";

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

// Reads at most `max` bytes of the body; null if it is longer.
async function boundedText(req: Request, max: number): Promise<string | null> {
  if (Number(req.headers.get("content-length") ?? 0) > max) return null;
  const buf = await req.arrayBuffer();
  return buf.byteLength > max ? null : new TextDecoder().decode(buf);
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
  if (req.method !== "POST") return json({ error: "method" }, 405);

  const key = env.SAGE_INTAKE_SESSION_KEY;
  const tsSecret = env.SAGE_INTAKE_TURNSTILE_SECRET;
  if (!key || key.length < 32 || !tsSecret) return json({ error: "not set up" }, 503); // fail closed
  const ip = req.headers.get("cf-connecting-ip") ?? "";
  const now = Date.now();
  const raw = await boundedText(req, BODY_MAX);
  if (raw === null) return json({ error: "too long" }, 413);
  let body: { token?: unknown; text?: unknown };
  try {
    body = JSON.parse(raw);
  } catch {
    return json({ error: "bad json" }, 400);
  }
  const box = intake(env);

  if (pathname === "/visitor/session") {
    if (typeof body.token !== "string" || !body.token) return json({ error: "no token" }, 400);
    if (!(await verifyTurnstile(env, body.token, tsSecret, ip))) return json({ error: "turnstile" }, 403);
    const line = b64url(await crypto.subtle.sign("HMAC", await hmacKey(key), new TextEncoder().encode(normaliseIp(ip))));
    const sid = await box.openSession(line, now);
    if (!sid) return json({ error: "too many sessions today" }, 429);
    return json({ session: await signSession(sid, key, now) });
  }

  if (pathname === "/visitor/chat") {
    const auth = req.headers.get("authorization") ?? "";
    const sid = auth.startsWith("Bearer ") ? await readSession(auth.slice(7), key, now) : null;
    if (!sid) return json({ error: "no session" }, 401);
    if (typeof body.text !== "string" || !body.text.trim()) return json({ error: "no text" }, 400);
    if (new TextEncoder().encode(body.text).byteLength > LIMITS.messageBytes) return json({ error: "too long" }, 413);
    const turn = await box.chat(sid, body.text, now, new URL(req.url).origin);
    return json({ reply: turn.reply }, turn.status);
  }
  return json({ error: "not found" }, 404);
}
