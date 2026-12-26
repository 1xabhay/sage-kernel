// The agent door: an anonymous MCP server over Streamable HTTP (plan C12). Two tools, no sampling,
// roots or logging. Whatever the caller says it is, the owner sees "claims to be ...".
import { McpServer } from "@modelcontextprotocol/server";
import { createMcpHandler } from "agents/mcp/server";
import { intake, normaliseIp, siteKey } from "./db";
import { Ask } from "./types";

const fields = Ask.pick({ from: true, contact: true, want: true, urgency: true }).shape;
const text = (t: string, isError = false) => ({ content: [{ type: "text" as const, text: t }], isError });

export function agentDoor(req: Request, env: Cloudflare.Env, ctx: ExecutionContext) {
  const ip = req.headers.get("cf-connecting-ip") ?? "unknown";
  const line = normaliseIp(ip);
  const origin = new URL(req.url).origin;
  const box = intake(env);
  // A server per request, so each tool call knows the caller's line for the cap.
  return createMcpHandler(() => {
    const s = new McpServer({ name: "sage-intake", version: "0.1.0" });
    s.registerTool(
      "submit_ask",
      {
        description:
          "Leave an ask for the owner. Name the person or organisation you act for in `from`. " +
          "Returns a token; keep it to call get_status. Nothing is sent or booked without the owner.",
        inputSchema: fields,
      },
      async (a) => {
        const token = await box.submit({ door: "agent", ...a }, line, origin, await siteKey(env.SAGE_INTAKE_SESSION_KEY, ip));
        if (!token) return text("Limit reached for today. Try again tomorrow (UTC).", true);
        return text(token);
      },
    );
    s.registerTool(
      "get_status",
      {
        description:
          'The status of an ask, by the token submit_ask gave, as JSON: {"status": "open" | "approved" | ' +
          '"declined" | "unknown"}. Once the owner approves, "reply" holds the owner\'s reply.',
        inputSchema: { token: Ask.shape.id },
      },
      async ({ token }) => text(JSON.stringify(await box.askStatus(token))),
    );
    return s;
  })(req, env, ctx);
}
