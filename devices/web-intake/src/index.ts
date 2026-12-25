import { DurableObject } from "cloudflare:workers";
import { ABOUT } from "./about";
import { workersAi } from "./model";
import { type Turn, chatTurn, openSession } from "./visitor";
import { visitorRoutes } from "./visitor-door";

// Holds the asks, approvals and per-contact memory in its SQLite (plan C2, C13, C15). Only the front
// Worker can call it: no route reaches it directly.
export class Intake extends DurableObject<Cloudflare.Env> {
  openSession(ipHash: string, now: number): string | null {
    return openSession(this.ctx.storage.sql, ipHash, now);
  }
  chat(sid: string, text: string, now: number): Promise<Turn> {
    return chatTurn(this.ctx.storage.sql, { sid, text, now }, { complete: workersAi(this.env.AI), about: ABOUT });
  }
}

export default {
  async fetch(req, env): Promise<Response> {
    return (await visitorRoutes(req, env)) ?? new Response("Not found", { status: 404 });
  },
} satisfies ExportedHandler<Cloudflare.Env>;

declare global {
  namespace Cloudflare {
    interface GlobalProps {
      mainModule: typeof import("./index");
    }
    interface Env {
      INTAKE: DurableObjectNamespace<Intake>;
      AI: Ai;
      SAGE_INTAKE_TURNSTILE_SECRET?: string; // wrangler secret put
      SAGE_INTAKE_SESSION_KEY?: string; // wrangler secret put; 32 or more random characters
    }
  }
}
