// The Intake Durable Object's SQLite (plan C2, C13, D5): asks, approvals, the outbox, owner sessions.
import type { Action, Ask } from "./types";

export const DAY_MS = 24 * 3600 * 1000;

export function migrate(sql: SqlStorage): void {
  sql.exec(`
    CREATE TABLE IF NOT EXISTS asks (
      id TEXT PRIMARY KEY, door TEXT NOT NULL, sender TEXT NOT NULL, contact TEXT, want TEXT NOT NULL,
      urgency TEXT NOT NULL, createdAt INTEGER NOT NULL, draft TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'open');
    -- One approval per ask and action, ever: a second one is a replay.
    CREATE TABLE IF NOT EXISTS approvals (
      askId TEXT NOT NULL, action TEXT NOT NULL, draftHash TEXT NOT NULL, createdAt INTEGER NOT NULL,
      expiresAt INTEGER NOT NULL, usedAt INTEGER, PRIMARY KEY (askId, action));
    -- What effects.ts released; get_status and the return link read it.
    CREATE TABLE IF NOT EXISTS outbox (askId TEXT NOT NULL, action TEXT NOT NULL, text TEXT NOT NULL,
      at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (tokenHash TEXT PRIMARY KEY, csrf TEXT NOT NULL,
      createdAt INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS setup_used (secretHash TEXT PRIMARY KEY);`);
}

export function addAsk(sql: SqlStorage, ask: Ask, draft: string): void {
  sql.exec(
    "INSERT INTO asks (id, door, sender, contact, want, urgency, createdAt, draft) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    ask.id, ask.door, ask.from, ask.contact ?? null, ask.want, ask.urgency, ask.createdAt, draft,
  );
}

export async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
export const draftHash = sha256;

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
