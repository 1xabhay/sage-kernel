// The ask store in the Intake DO's SQLite, the per-IP cap, and the home pull (plan C7, C11, I7).
import type { Ask } from "./types";

export const ASKS_PER_IP_PER_DAY = 3;
const PAGE = 100;

const hex = (bytes: number) =>
  [...crypto.getRandomValues(new Uint8Array(bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");

export function initAsks(sql: SqlStorage) {
  sql.exec(`CREATE TABLE IF NOT EXISTS asks (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, token TEXT UNIQUE NOT NULL,
    door TEXT NOT NULL, sender TEXT NOT NULL, contact TEXT, want TEXT NOT NULL, urgency TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new', created_at INTEGER NOT NULL)`);
  sql.exec("CREATE TABLE IF NOT EXISTS caps (ip TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (ip, day))");
}

// Synchronous, so the cap check and the insert are one step in the DO. Null when the IP is over its cap.
// `id` names the ask to the owner (in the push and the owner page); only `token` reads its status.
export function addAsk(sql: SqlStorage, a: Omit<Ask, "id" | "createdAt">, ip: string) {
  const day = new Date().toISOString().slice(0, 10); // the cap resets at 00:00 UTC
  sql.exec("DELETE FROM caps WHERE day < ?", day);
  const used = sql.exec<{ n: number }>("SELECT n FROM caps WHERE ip = ? AND day = ?", ip, day).toArray()[0]?.n ?? 0;
  if (used >= ASKS_PER_IP_PER_DAY) return null;
  sql.exec("INSERT INTO caps VALUES (?, ?, 1) ON CONFLICT (ip, day) DO UPDATE SET n = n + 1", ip, day);
  const id = hex(8);
  const token = hex(16);
  sql.exec(
    "INSERT INTO asks (id, token, door, sender, contact, want, urgency, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    id, token, a.door, a.from, a.contact ?? null, a.want, a.urgency, Date.now(),
  );
  return { id, token };
}

export function askStatus(sql: SqlStorage, token: string): string {
  return sql.exec<{ status: string }>("SELECT status FROM asks WHERE token = ?", token).toArray()[0]?.status ?? "unknown";
}

// The rows home pulls: everything after the cursor, never the token.
export function asksAfter(sql: SqlStorage, cursor: number) {
  const rows = sql
    .exec<Record<string, string | number | null>>(
      "SELECT seq, id, door, sender, contact, want, urgency, status, created_at FROM asks WHERE seq > ? ORDER BY seq LIMIT ?",
      cursor, PAGE,
    )
    .toArray();
  const asks = rows.map((r) => ({
    id: r.id, door: r.door, from: r.sender, shownAs: `claims to be ${r.sender}`, contact: r.contact,
    want: r.want, urgency: r.urgency, status: r.status, createdAt: r.created_at,
  }));
  return { asks, cursor: rows.length ? (rows[rows.length - 1].seq as number) : cursor };
}

// Constant time: both sides are hashed first, so length and content leak nothing (SECURITY.md).
async function sameSecret(a: string, b: string) {
  const enc = (s: string) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return crypto.subtle.timingSafeEqual(await enc(a), await enc(b));
}

// GET /owner/asks?cursor=N for the home pull (C7). It takes no body and reads only the cursor: no route
// accepts home data (I7). Fails closed when the token is unset or shorter than 32 characters.
export async function homePull(req: Request, env: Cloudflare.Env): Promise<Response> {
  if (req.method !== "GET") return new Response("Method not allowed", { status: 405, headers: { allow: "GET" } });
  const secret = env.SAGE_INTAKE_HOME_TOKEN ?? "";
  const given = req.headers.get("authorization")?.replace(/^Bearer /, "") ?? "";
  if (secret.length < 32 || !(await sameSecret(given, secret))) return new Response("Unauthorized", { status: 401 });
  const cursor = Math.max(0, Number(new URL(req.url).searchParams.get("cursor")) || 0);
  return Response.json(await env.INTAKE.get(env.INTAKE.idFromName("owner")).asksAfter(cursor));
}
