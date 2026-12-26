// The home pull (plan C7, I7): GET /owner/asks?cursor=N, with the home bearer token.
import { intake } from "./db";

const PAGE = 100;

// The rows home pulls: everything after the cursor, never the token or the draft.
export function asksAfter(sql: SqlStorage, cursor: number) {
  const rows = sql
    .exec<Record<string, string | number | null>>(
      "SELECT seq, id, channel, sender, contact, body, urgency, spam, status, created_at FROM asks WHERE seq > ? ORDER BY seq LIMIT ?",
      cursor, PAGE,
    )
    .toArray();
  const asks = rows.map((r) => ({
    id: r.id, door: r.channel, from: r.sender, shownAs: `claims to be ${r.sender}`, contact: r.contact,
    want: r.body, urgency: r.urgency, spam: r.spam === 1, status: r.status, createdAt: r.created_at,
  }));
  return { asks, cursor: rows.length ? (rows[rows.length - 1].seq as number) : cursor };
}

// Constant time: both sides are hashed first, so length and content leak nothing (SECURITY.md).
async function sameSecret(a: string, b: string) {
  const enc = (s: string) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return crypto.subtle.timingSafeEqual(await enc(a), await enc(b));
}

// It takes no body and reads only the cursor: no route accepts home data (I7). Fails closed when the token
// is unset or shorter than 32 characters. It reads the bearer token only, never the owner cookie.
export async function homePull(req: Request, env: Cloudflare.Env): Promise<Response> {
  if (req.method !== "GET") return new Response("Method not allowed", { status: 405, headers: { allow: "GET" } });
  const secret = env.SAGE_INTAKE_HOME_TOKEN ?? "";
  const given = req.headers.get("authorization")?.replace(/^Bearer /, "") ?? "";
  if (secret.length < 32 || !(await sameSecret(given, secret))) return new Response("Unauthorized", { status: 401 });
  const cursor = Math.max(0, Number(new URL(req.url).searchParams.get("cursor")) || 0);
  return Response.json(await intake(env).asksAfter(cursor));
}
