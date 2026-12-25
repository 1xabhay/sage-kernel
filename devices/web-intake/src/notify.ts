// The urgent push to the owner's phone (plan C4, C5, D1), from both doors: standard Web Push straight to the
// browser's push service, signed with VAPID (RFC 8292). The push is empty, so no visitor text, token or id
// leaves the Worker; the service worker (/owner/sw.js) shows a fixed "Urgent ask" and opens /owner, which asks
// for owner auth. The push approves nothing.
import { take } from "./db";
import { send } from "./effects";

// For the whole Worker, so a flood of urgent asks from many lines cannot flood the phone.
export const URGENT_PUSHES_PER_DAY = 10;
// The phones kept (the newest); an older one is dropped when the owner subscribes another.
export const PHONES = 5;

type Env = { SAGE_INTAKE_VAPID_PRIVATE?: string; SAGE_INTAKE_ICS_URL?: string };

const b64u = (b: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64u = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

// The secret is the private key as a JWK (`make vapid`); it holds the public point too.
function vapidKey(env: Env): JsonWebKey | null {
  try {
    const jwk = JSON.parse(env.SAGE_INTAKE_VAPID_PRIVATE ?? "") as JsonWebKey;
    return jwk.d && jwk.x && jwk.y ? jwk : null;
  } catch {
    return null;
  }
}

// The public key as the browser's subscribe() wants it: the uncompressed point, base64url. Null with no key.
export function vapidPublic(env: Env): string | null {
  const jwk = vapidKey(env);
  return jwk ? b64u(new Uint8Array([4, ...unb64u(jwk.x!), ...unb64u(jwk.y!)])) : null;
}

// One empty push to every subscribed phone; returns how many the push services took. A 404 or 410 means the
// subscription is gone, so it is deleted. origin is the VAPID subject: the push service may contact it.
export async function pushAll(sql: SqlStorage, env: Env, origin: string): Promise<number> {
  const jwk = vapidKey(env);
  const phones = sql.exec("SELECT endpoint FROM push_subs").toArray().map((r) => String(r.endpoint));
  if (!jwk || !phones.length) return 0;
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const enc = (o: unknown) => b64u(new TextEncoder().encode(JSON.stringify(o)));
  let sent = 0;
  for (const endpoint of phones) {
    try {
      const exp = Math.floor(Date.now() / 1000) + 3600;
      const unsigned = `${enc({ typ: "JWT", alg: "ES256" })}.${enc({ aud: new URL(endpoint).origin, exp, sub: origin })}`;
      const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, new TextEncoder().encode(unsigned));
      const res = await send(env, endpoint, {
        method: "POST",
        headers: { authorization: `vapid t=${unsigned}.${b64u(sig)}, k=${vapidPublic(env)}`, ttl: "86400", urgency: "high" },
        body: "",
      });
      if (res.ok) sent++;
      else if (res.status === 404 || res.status === 410) sql.exec("DELETE FROM push_subs WHERE endpoint = ?", endpoint);
      else console.warn("push failed", res.status, (await res.text()).slice(0, 300));
    } catch (e) {
      // The ask is already saved, and the owner list and the home pull still show it.
      console.warn("push failed", (e as Error).name);
    }
  }
  return sent;
}

// At most one push per ask a day, and URGENT_PUSHES_PER_DAY in all. The caps are taken before the send,
// in one synchronous step of the DO.
export async function pushUrgent(sql: SqlStorage, env: Env, origin: string, id: string, now: number) {
  if (!vapidKey(env) || !take(sql, `push:${id}`, now, 1) || !take(sql, "push", now, URGENT_PUSHES_PER_DAY)) return;
  await pushAll(sql, env, origin);
}
