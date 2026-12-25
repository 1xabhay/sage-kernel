import { DurableObject } from "cloudflare:workers";
import { agentDoor } from "./agentdoor";
import { addAsk, askStatus, asksAfter, homePull, initAsks } from "./asks";
import type { Ask } from "./types";

// Holds the asks, approvals and per-contact memory in its SQLite (plan C2, C13, C15). One instance, "owner".
export class Intake extends DurableObject {
  constructor(ctx: DurableObjectState, env: Cloudflare.Env) {
    super(ctx, env);
    initAsks(ctx.storage.sql);
  }
  addAsk(a: Omit<Ask, "id" | "createdAt">, ip: string) {
    return addAsk(this.ctx.storage.sql, a, ip);
  }
  askStatus(token: string) {
    return askStatus(this.ctx.storage.sql, token);
  }
  asksAfter(cursor: number) {
    return asksAfter(this.ctx.storage.sql, cursor);
  }
}

export default {
  async fetch(req, env, ctx): Promise<Response> {
    const { pathname } = new URL(req.url);
    if (pathname === "/mcp") return agentDoor(req, env, ctx);
    if (pathname === "/owner/asks") return homePull(req, env);
    return new Response("Not found", { status: 404 });
  },
} satisfies ExportedHandler<Cloudflare.Env>;

declare global {
  namespace Cloudflare {
    interface GlobalProps {
      mainModule: typeof import("./index");
    }
    interface Env {
      INTAKE: DurableObjectNamespace<Intake>;
      SAGE_INTAKE_HOME_TOKEN?: string; // home's bearer token for GET /owner/asks, 32+ characters
      SAGE_INTAKE_NTFY_TOPIC?: string; // random, 128+ bits: anyone who knows it reads the pushes
    }
  }
}
