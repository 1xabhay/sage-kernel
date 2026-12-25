import { DurableObject } from "cloudflare:workers";

// Holds the asks, approvals and per-contact memory in its SQLite (plan C2, C13, C15). Empty until the lanes fill it.
export class Intake extends DurableObject {}

export default {
  async fetch(): Promise<Response> {
    return new Response("Not found", { status: 404 });
  },
} satisfies ExportedHandler;

declare global {
  namespace Cloudflare {
    interface GlobalProps {
      mainModule: typeof import("./index");
    }
    interface Env {
      INTAKE: DurableObjectNamespace<Intake>;
    }
  }
}
