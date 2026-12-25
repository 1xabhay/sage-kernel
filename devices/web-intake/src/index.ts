import { DurableObject } from "cloudflare:workers";
import { migrate } from "./db";
import { owner } from "./owner";

// Holds the asks, approvals and per-contact memory in its SQLite (plan C2, C13, C15). One instance.
export class Intake extends DurableObject<Cloudflare.Env> {
  constructor(ctx: DurableObjectState, env: Cloudflare.Env) {
    super(ctx, env);
    migrate(ctx.storage.sql);
  }

  async fetch(req: Request): Promise<Response> {
    return owner(req, this.ctx.storage.sql, this.env.SAGE_INTAKE_OWNER_SECRET);
  }
}

// The front Worker only routes (plan C15).
export default {
  async fetch(req, env): Promise<Response> {
    const path = new URL(req.url).pathname;
    if (path === "/owner" || path.startsWith("/owner/")) return env.INTAKE.get(env.INTAKE.idFromName("intake")).fetch(req);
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
      SAGE_INTAKE_OWNER_SECRET?: string; // `wrangler secret put`, at least 32 characters
    }
  }
}
