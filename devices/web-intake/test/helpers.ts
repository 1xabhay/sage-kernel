import { exports } from "cloudflare:workers";

// workers.dev passes the MCP handler's default host check, as a deployed Worker without a custom domain does.
export const BASE = "https://sage-intake.example.workers.dev";
export const HOME_TOKEN = "test-home-token-not-a-secret-0123456789"; // the same placeholder as vitest.config.ts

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

export async function pull(cursor = 0, headers: Record<string, string> = { authorization: `Bearer ${HOME_TOKEN}` }) {
  return exports.default.fetch(`${BASE}/owner/asks?cursor=${cursor}`, { headers });
}
