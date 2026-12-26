// The Intake Durable Object's SQLite (plan C2, C13, D5), one schema for every lane: asks, approvals, the
// outbox, daily caps, owner sessions and sign-in codes, the owner's phones and visitor sessions. Only the
// constructor runs migrate().
import type { Action, Ask } from "./types";

export const DAY_MS = 24 * 3600 * 1000;

// Every route uses this one object: the MCP door, the visitor door, the owner pages and the home pull.
export const INTAKE_NAME = "intake";
export const intake = (env: Cloudflare.Env) => env.INTAKE.getByName(INTAKE_NAME);

export function migrate(sql: SqlStorage): void {
  sql.exec(`
    -- One row per ask, from either door. seq orders the home pull; token is the agent's only way to read
    -- the status; reply_hash is the hash of the visitor's return-link token (the token itself is not kept);
    -- id names the ask to the owner. sender and contact are what the sender claims.
    CREATE TABLE IF NOT EXISTS asks (
      seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, token TEXT UNIQUE NOT NULL,
      reply_hash TEXT UNIQUE,
      channel TEXT NOT NULL, sender TEXT NOT NULL, contact TEXT, body TEXT NOT NULL, urgency TEXT NOT NULL,
      draft TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL);
    -- One approval per ask and action, ever: a second one is a replay.
    CREATE TABLE IF NOT EXISTS approvals (
      askId TEXT NOT NULL, action TEXT NOT NULL, draftHash TEXT NOT NULL, createdAt INTEGER NOT NULL,
      expiresAt INTEGER NOT NULL, usedAt INTEGER, PRIMARY KEY (askId, action));
    -- What effects.ts released; get_status reads it.
    CREATE TABLE IF NOT EXISTS outbox (askId TEXT NOT NULL, action TEXT NOT NULL, text TEXT NOT NULL,
      at INTEGER NOT NULL);
    -- Daily counters, keyed by what they count: a normalised line or /48 (ask:, session:), an ask (push:<id>),
    -- or the whole Worker (turns, push).
    CREATE TABLE IF NOT EXISTS caps (day INTEGER NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL,
      PRIMARY KEY (day, key));
    -- secretHash: the hash of the owner secret that made the session. A new secret ends every older session.
    CREATE TABLE IF NOT EXISTS owner_sessions (tokenHash TEXT PRIMARY KEY, csrf TEXT NOT NULL,
      createdAt INTEGER NOT NULL, secretHash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS setup_used (secretHash TEXT PRIMARY KEY);
    -- A one-time code that signs in another device (a Home Screen app has its own cookies): its hash only.
    CREATE TABLE IF NOT EXISTS device_links (codeHash TEXT PRIMARY KEY, expiresAt INTEGER NOT NULL,
      secretHash TEXT NOT NULL);
    -- The owner's phones for the urgent push: a push service endpoint each (notify.ts PHONES at most).
    CREATE TABLE IF NOT EXISTS push_subs (endpoint TEXT PRIMARY KEY, createdAt INTEGER NOT NULL);
    -- line: the keyed hash of the visitor's normalised address, for the line's share of the day's turns.
    CREATE TABLE IF NOT EXISTS visitor_sessions (sid TEXT PRIMARY KEY, ask_id TEXT NOT NULL,
      turns INTEGER NOT NULL, created_at INTEGER NOT NULL, line TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS messages (sid TEXT, role TEXT, content TEXT, at INTEGER);`);
  // class: needs_you, pitch or spam (triage.ts; evals/round2). Added after the first deploy; it replaces the
  // spam flag of evals/spam (spam = 1 becomes spam).
  const has = (col: string) => sql.exec("SELECT 1 FROM pragma_table_info('asks') WHERE name = ?", col).toArray().length > 0;
  if (!has("class")) sql.exec("ALTER TABLE asks ADD COLUMN class TEXT NOT NULL DEFAULT 'needs_you'");
  if (has("spam")) {
    sql.exec("UPDATE asks SET class = 'spam' WHERE spam = 1");
    sql.exec("ALTER TABLE asks DROP COLUMN spam");
  }
  // blasted: 1 once the ask was part of a blast (markBlast); it stays spam for the rest of its turns.
  if (!has("blasted")) sql.exec("ALTER TABLE asks ADD COLUMN blasted INTEGER NOT NULL DEFAULT 0");
  // The hashes of an ask's normalised texts today, with its site (siteKey), for blasts (markBlast).
  sql.exec(`CREATE TABLE IF NOT EXISTS blasts (ask_id TEXT NOT NULL, hash TEXT NOT NULL, day INTEGER NOT NULL,
    site TEXT NOT NULL, PRIMARY KEY (ask_id, hash))`);
}

// A blast (evals/round2): the same text from BLAST_SITES or more sites in one UTC day. Texts are compared
// without case, spacing, digits, links and e-mail addresses; under 20 letters they are too common to compare.
export const BLAST_SITES = 3;
export function blastKey(text: string): string | null {
  const t = text.toLowerCase().replace(/https?:\/\/\S+|www\.\S+|\S+@\S+/g, " ").replace(/[^\p{L}]+/gu, " ").trim();
  return t.length >= 20 ? t : null;
}

// One site per IPv4 address or IPv6 /48, so one network cannot fake a blast with many /64s. Keyed with the
// session key, as the visitor door's line hash is: the address itself is never stored. Null without the key.
export async function siteKey(secret: string | undefined, ip: string): Promise<string | null> {
  if (!secret || secret.length < 32) return null;
  const line = normaliseIp(ip);
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`site:${site48(line) ?? line}`));
  return [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export const purgeBlasts = (sql: SqlStorage, now: number) => sql.exec("DELETE FROM blasts WHERE day < ?", utcDay(now));

// Records the ask's texts (each message, and all of them joined) for its site; true when the ask is part of a
// blast, now or on an earlier turn (sticky). The open copies of a blast become spam, never urgent, except the
// first ask if the triage had already judged it needs_you and urgent: a blast never demotes it. Earlier copies
// may have pushed before the blast was known (the push caps hold them). With no site, it only reads the flag.
// ponytail: exact match after normalising; a template with one word changed per copy is not caught.
export async function markBlast(sql: SqlStorage, askId: string, site: string | null, texts: string[], now: number): Promise<boolean> {
  const keys = [...new Set(texts.map(blastKey).filter((k): k is string => !!k))];
  const hashes = await Promise.all(keys.map(sha256));
  const day = utcDay(now);
  purgeBlasts(sql, now);
  if (site)
    for (const h of hashes)
      sql.exec(
        "INSERT OR IGNORE INTO blasts (ask_id, hash, day, site) SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM asks WHERE id = ?)",
        askId, h, day, site, askId,
      );
  for (const h of hashes) {
    if (Number(sql.exec("SELECT COUNT(DISTINCT site) AS n FROM blasts WHERE day = ? AND hash = ?", day, h).one().n) < BLAST_SITES) continue;
    const first = sql.exec(
      "SELECT id, class, urgency, blasted FROM asks WHERE id IN (SELECT ask_id FROM blasts WHERE day = ? AND hash = ?) ORDER BY seq LIMIT 1",
      day, h,
    ).toArray()[0];
    const keep = first && first.class === "needs_you" && first.urgency === "urgent" && first.blasted === 0 ? String(first.id) : "";
    sql.exec(
      "UPDATE asks SET blasted = 1 WHERE status = 'open' AND id != ? AND id IN (SELECT ask_id FROM blasts WHERE day = ? AND hash = ?)",
      keep, day, h,
    );
  }
  sql.exec("UPDATE asks SET class = 'spam', urgency = CASE urgency WHEN 'urgent' THEN 'normal' ELSE urgency END WHERE blasted = 1 AND status = 'open'");
  return Number(sql.exec("SELECT blasted FROM asks WHERE id = ?", askId).toArray()[0]?.blasted ?? 0) === 1;
}

export const hex = (bytes: number) =>
  [...crypto.getRandomValues(new Uint8Array(bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");

// Inserts a new ask and returns its token (128 random bits).
export function addAsk(sql: SqlStorage, ask: Ask, draft = ""): string {
  const token = hex(16);
  sql.exec(
    "INSERT INTO asks (id, token, channel, sender, contact, body, urgency, draft, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
    ask.id, token, ask.door, ask.from, ask.contact ?? null, ask.want, ask.urgency, draft, ask.createdAt,
  );
  return token;
}

export const utcDay = (now: number) => Math.floor(now / DAY_MS);

// Asks stored in one UTC day, so many lines cannot fill the store or the owner's list. Each door has its own
// ceiling (caps keys asks:agent and asks:visitor), so the anonymous MCP door cannot use up the visitor door's
// day. Over it, that door refuses new asks until 00:00 UTC (fail closed, as Sage is "full today").
export const ASKS_PER_DAY = { agent: 200, visitor: 200 };
// The MCP door's cap on one IPv6 /48 (one site), across all its /64 lines.
export const ASKS_PER_48_PER_DAY = 10;
// The /48 of a normalised IPv6 line ("a:b:c:d::/64"); null for IPv4.
export const site48 = (line: string) => (line.endsWith("::/64") ? `${line.split(":").slice(0, 3).join(":")}::/48` : null);

// Adds 1 to today's counter for key if it is under limit; false when the cap is reached. Synchronous, so
// the check and the write are one step in the DO. Counters reset at 00:00 UTC.
export function take(sql: SqlStorage, key: string, now: number, limit: number): boolean {
  const day = utcDay(now);
  sql.exec("DELETE FROM caps WHERE day < ?", day);
  const n = Number(sql.exec("SELECT n FROM caps WHERE day = ? AND key = ?", day, key).toArray()[0]?.n ?? 0);
  if (n >= limit) return false;
  sql.exec("INSERT INTO caps VALUES (?, ?, 1) ON CONFLICT (day, key) DO UPDATE SET n = n + 1", day, key);
  return true;
}

// One home line, one key: IPv4 as is, IPv4-mapped IPv6 as IPv4, IPv6 as its /64 (one line holds a /64,
// so rotating addresses inside it must not reset a cap).
export function normaliseIp(ip: string): string {
  const v4 = ip.match(/^(?:::ffff:)?(\d{1,3}(?:\.\d{1,3}){3})$/i);
  if (v4) return v4[1];
  if (!ip.includes(":")) return ip;
  const [head, tail] = ip.toLowerCase().split("::");
  const h = head ? head.split(":") : [];
  const t = tail ? tail.split(":") : [];
  const full = [...h, ...Array(Math.max(0, 8 - h.length - t.length)).fill("0"), ...t];
  return `${full.slice(0, 4).map((x) => x.replace(/^0+(?=.)/, "")).join(":")}::/64`;
}

export async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
// What the owner saw on the ask page: the hash goes in the approve form, is stored with the approval, and
// release() checks it again. A change to any of these after the page loaded makes the approval void.
export const askHash = (a: Record<string, unknown>) =>
  sha256(JSON.stringify([a.sender, a.contact ?? null, a.body, a.urgency, a.draft]));

// Records the owner's approval. False when one already exists for this ask and action (a replay).
// Only the owner route calls this.
export function approve(sql: SqlStorage, askId: string, action: Action, hash: string, now: number): boolean {
  return (
    sql.exec(
      "INSERT OR IGNORE INTO approvals (askId, action, draftHash, createdAt, expiresAt) VALUES (?, ?, ?, ?, ?)",
      askId, action, hash, now, now + DAY_MS,
    ).rowsWritten > 0
  );
}

// What get_status (by token) or the visitor's return link (by reply_hash) tells the sender: the status, and
// once the owner approved, the released reply.
export function askStatus(
  sql: SqlStorage, key: string, by: "token" | "reply_hash" = "token",
): { status: string; reply?: string } {
  const a = sql.exec(`SELECT id, status FROM asks WHERE ${by} = ?`, key).toArray()[0];
  if (!a) return { status: "unknown" };
  const out = sql.exec("SELECT text FROM outbox WHERE askId = ? ORDER BY at DESC LIMIT 1", a.id).toArray()[0];
  return out ? { status: String(a.status), reply: String(out.text) } : { status: String(a.status) };
}
