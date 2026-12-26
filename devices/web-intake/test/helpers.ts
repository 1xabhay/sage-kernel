import { env, exports } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { vi } from "vitest";
import type { Intake } from "../src/index";
import type { Complete } from "../src/model";

// workers.dev passes the MCP handler's default host check, as a deployed Worker without a custom domain does.
export const BASE = "https://sage-intake.example.workers.dev";
export const HOME_TOKEN = "test-home-token-not-a-secret-0123456789"; // the same placeholder as vitest.config.ts
export const SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify";
// A subscribed phone, as Safari on iPhone would give it.
export const PHONE = "https://web.push.apple.com/QTEST-not-a-real-device";

// The one Intake object every route uses.
export const intakeStub = () => env.INTAKE.getByName("intake");

let n = 0;
// One JSON-RPC call to the MCP door. The stateless handler may answer as JSON or as one SSE event.
export async function mcp(method: string, params: unknown, ip = "198.51.100.1") {
  const res = await exports.default.fetch(`${BASE}/mcp`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      "mcp-protocol-version": "2025-11-25",
      "cf-connecting-ip": ip,
      host: new URL(BASE).host, // a real request always carries it; the handler checks it
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: ++n, method, params }),
  });
  const text = await res.text();
  const json = text.startsWith("{") ? text : text.split("\n").find((l) => l.startsWith("data:"))?.slice(5);
  if (!json) throw new Error(`/mcp gave ${res.status}: ${text}`);
  return JSON.parse(json);
}

export async function submit(args: Record<string, string>, ip?: string) {
  const r = await mcp("tools/call", { name: "submit_ask", arguments: args }, ip);
  return r.result as { isError?: boolean; content: { type: string; text: string }[] };
}

export async function status(token: string) {
  const r = await mcp("tools/call", { name: "get_status", arguments: { token } });
  return JSON.parse(r.result.content[0].text) as { status: string; reply?: string };
}

export async function pull(cursor = 0, headers: Record<string, string> = { authorization: `Bearer ${HOME_TOKEN}` }) {
  return exports.default.fetch(`${BASE}/owner/asks?cursor=${cursor}`, { headers });
}

// Every outbound call, answered with no network: siteverify passes any token, anything else says ok.
// Returns where each call went and what it held. The body is read here, inside the caller's context: a
// request made in the Durable Object cannot be read from the test.
export function fakeOutside() {
  const calls: { url: string; body: string }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = new Request(input as RequestInfo, init);
    calls.push({ url: req.url, body: await req.text() });
    return req.url === SITEVERIFY ? Response.json({ success: true }) : new Response("{}");
  });
  return calls;
}

// Every ask the home pull gives, all pages.
export async function pullAll() {
  const asks: { id: string; want: string; door: string }[] = [];
  for (let cursor = 0; ; ) {
    const page = (await (await pull(cursor)).json()) as { asks: typeof asks; cursor: number };
    if (!page.asks.length) return asks;
    asks.push(...page.asks);
    cursor = page.cursor;
  }
}

// A visitor with a session: returns a function that sends one chat message.
export async function visitor(ip: string) {
  const post = (path: string, body: unknown, headers: Record<string, string> = {}) =>
    exports.default.fetch(`${BASE}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json", "cf-connecting-ip": ip, ...headers },
      body: JSON.stringify(body),
    });
  const res = await post("/visitor/session", { token: crypto.randomUUID() });
  const { session } = (await res.json()) as { session: string };
  if (!session) throw new Error(`/visitor/session gave ${res.status}`);
  return (text: string) => post("/visitor/chat", { text }, { authorization: `Bearer ${session}` });
}

const hex = async (s: string) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)))]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");

// An owner session written straight into owner_sessions, as the one-time setup link would make it: bound to
// the hash of the current owner secret.
export async function ownerSession() {
  const token = crypto.randomUUID() + crypto.randomUUID();
  const csrf = crypto.randomUUID() + crypto.randomUUID();
  const tokenHash = await hex(token);
  const secretHash = await hex(env.SAGE_INTAKE_OWNER_SECRET!);
  await runInDurableObject(intakeStub(), (_o, state) => {
    state.storage.sql.exec(
      "INSERT INTO owner_sessions (tokenHash, csrf, createdAt, secretHash) VALUES (?, ?, ?, ?)",
      tokenHash, csrf, Date.now(), secretHash,
    );
  });
  return { cookie: `owner=${token}`, csrf };
}

// The owner's phone, subscribed to urgent pushes.
export const addPhone = () =>
  runInDurableObject(intakeStub(), (_o, s) => {
    s.storage.sql.exec("INSERT OR IGNORE INTO push_subs (endpoint, createdAt) VALUES (?, 0)", PHONE);
  });

// A model whose urgency judgment is always urgent (src/triage.ts): the claim alone no longer pushes.
export const judgedUrgent: Complete = async () => '{"class": "needs_you", "urgency": "urgent", "reason": "test"}';

// Runs fn with the Intake object's model swapped for a stub, then puts the real one back.

export async function withModel<T>(model: Complete, fn: () => Promise<T>, about?: string): Promise<T> {
  await runInDurableObject(intakeStub(), (o: Intake) => {
    o.complete = model;
    if (about) o.about = about;
  });
  try {
    return await fn();
  } finally {
    await runInDurableObject(intakeStub(), (o: Intake) => {
      o.complete = undefined;
      o.about = undefined;
    });
  }
}
