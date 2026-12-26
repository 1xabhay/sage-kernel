// The only module that sends anything (plan C3, C8). The I2 test fails on any other outward call site.
// v1 sends no email: an approval releases the reply (get_status) and the owner page offers a mailto: link.
// send() carries the Web Push to the owner's phone (C4), Turnstile siteverify (C11) and the calendar fetch (C9).
import { decide, type Principal } from "./gate";
import { askHash } from "./db";

// Each allowed host with the one method it gets.
const FIXED: Record<string, "POST"> = { "challenges.cloudflare.com": "POST" };
// The browsers' push services (Safari, Chrome, Firefox, Edge), POST only. The owner page subscribes only an
// endpoint on one of these hosts.
const PUSH = ["web.push.apple.com", "fcm.googleapis.com"];
const PUSH_SUFFIXES = [".push.services.mozilla.com", ".notify.windows.com"];
export const pushHost = (host: string) => PUSH.includes(host) || PUSH_SUFFIXES.some((s) => host.endsWith(s));

// The owner's calendar host comes from the secret ICS URL, https only, and gets GET only.
function allowed(env: { SAGE_INTAKE_ICS_URL?: string }, host: string): "GET" | "POST" | undefined {
  if (Object.hasOwn(FIXED, host)) return FIXED[host];
  if (pushHost(host)) return "POST";
  try {
    const ics = new URL(env.SAGE_INTAKE_ICS_URL ?? "");
    if (ics.protocol === "https:" && ics.hostname === host) return "GET";
  } catch {
    // no ICS URL, or a bad one: no calendar host
  }
  return undefined;
}

export async function send(
  env: { SAGE_INTAKE_ICS_URL?: string },
  url: string,
  init: { method: "GET" | "POST"; body?: BodyInit; headers?: HeadersInit },
): Promise<Response> {
  const u = new URL(url); // throws on a bad URL
  if (u.protocol !== "https:" || u.username || u.password || allowed(env, u.hostname) !== init.method)
    throw new Error("effects: host not on the allowlist");
  // "manual": a redirect comes back as a 3xx and is never followed, so it cannot leave the allowlist.
  // ("error" needs a compatibility flag in workerd.)
  // The flag marks this one call as send()'s: test/setup.ts fails any fetch made while it is unset.
  const g = globalThis as { __sageIntakeSend?: boolean };
  g.__sageIntakeSend = true;
  try {
    return fetch(u, { ...init, redirect: "manual" });
  } finally {
    g.__sageIntakeSend = false;
  }
}

// A link for the owner to click; it sends nothing. Null when the claimed address could add a header or a
// second recipient. No '%' in the address: a mail client decodes %XX there (%2C a comma, %0D%0A a header).
export function mailto(to: string, subject: string, body: string): string | null {
  if (!/^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(to)) return null;
  return `mailto:${to}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

// Releases the ask's draft as its reply. Needs an unused approval, under 24 h old, of this exact ask and draft
// (askHash: sender, contact, body, urgency, draft), and the gate's allow for this principal. Uses it up.
export async function release(sql: SqlStorage, askId: string, by: Principal, now: number): Promise<boolean> {
  const ask = sql.exec("SELECT * FROM asks WHERE id = ?", askId).toArray()[0];
  if (!ask) return false;
  const hash = await askHash(ask);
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
