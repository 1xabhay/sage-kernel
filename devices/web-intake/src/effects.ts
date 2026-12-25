// The only module that sends anything (plan C3, C8). The I2 test fails on any other outward call site.
// v1 sends no email: an approval releases the reply (get_status, the return link) and the owner page
// offers a mailto: link. post() is for the ntfy push (C4) and Turnstile siteverify (C11).
import { decide, type Principal } from "./gate";
import { sha256 } from "./db";

export const ALLOWED_HOSTS = new Set(["ntfy.sh", "challenges.cloudflare.com"]);

export async function post(url: string, body: BodyInit, headers?: HeadersInit): Promise<Response> {
  const u = new URL(url); // throws on a bad URL
  if (u.protocol !== "https:" || u.username || u.password || !ALLOWED_HOSTS.has(u.hostname))
    throw new Error("effects: host not on the allowlist");
  return fetch(u, { method: "POST", body, headers, redirect: "error" });
}

// A link for the owner to click; it sends nothing. Null when the claimed address could add a header or a
// second recipient.
export function mailto(to: string, subject: string, body: string): string | null {
  if (!/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(to)) return null;
  return `mailto:${to}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

// Releases the ask's draft as its reply. Needs an unused approval, under 24 h old, of this exact draft, and
// the gate's allow for this principal. Uses the approval up.
export async function release(sql: SqlStorage, askId: string, by: Principal, now: number): Promise<boolean> {
  const ask = sql.exec("SELECT draft FROM asks WHERE id = ?", askId).toArray()[0];
  if (!ask) return false;
  const hash = await sha256(String(ask.draft));
  const approved =
    sql
      .exec(
        "SELECT 1 FROM approvals WHERE askId = ? AND action = 'send_email' AND draftHash = ? AND usedAt IS NULL AND expiresAt >= ?",
        askId, hash, now,
      )
      .toArray().length === 1;
  if (decide(by, "send_email", approved) !== "allow") return false;
  sql.exec("UPDATE approvals SET usedAt = ? WHERE askId = ? AND action = 'send_email'", now, askId);
  sql.exec("INSERT INTO outbox (askId, action, text, at) VALUES (?, 'send_email', ?, ?)", askId, ask.draft, now);
  return true;
}
