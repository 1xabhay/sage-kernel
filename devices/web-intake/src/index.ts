import { DurableObject } from "cloudflare:workers";
import { migrate } from "./db";
import { owner } from "./owner";
import { ABOUT } from "./about";
import { workersAi } from "./model";
import { type Turn, chatTurn, openSession } from "./visitor";
import { visitorRoutes } from "./visitor-door";
import { busy, freeSlots, hours, promptLine, type Interval } from "./calendar";

const DAY = 86_400_000;
const REFRESH = 30 * 60_000;

// Integration check only: the union of the lanes' Intake objects.
export class Intake extends DurableObject<Cloudflare.Env> {
  constructor(ctx: DurableObjectState, env: Cloudflare.Env) {
    super(ctx, env);
    migrate(ctx.storage.sql);
  }

  async fetch(req: Request): Promise<Response> {
    return owner(req, this.ctx.storage.sql, this.env.SAGE_INTAKE_OWNER_SECRET);
  }

  openSession(ipHash: string, now: number): string | null {
    return openSession(this.ctx.storage.sql, ipHash, now);
  }
  chat(sid: string, text: string, now: number): Promise<Turn> {
    return chatTurn(this.ctx.storage.sql, { sid, text, now }, { complete: workersAi(this.env.AI), about: ABOUT });
  }

  async calendar(about: string): Promise<string> {
    const h = hours(about);
    if (!h) return "";
    const s = this.ctx.storage;
    if ((await s.get("tz")) !== h.tz) await s.put("tz", h.tz);
    if ((await s.getAlarm()) === null) await s.setAlarm(Date.now());
    const cached = await s.get<Interval[]>("busy");
    if (!cached) return "";
    const slots = freeSlots(cached, { from: Date.now(), days: 14, tz: h.tz, hours: h.hours, minutes: 30, max: 3 });
    return promptLine(slots, h.tz);
  }

  async alarm(): Promise<void> {
    const s = this.ctx.storage;
    await s.setAlarm(Date.now() + REFRESH);
    const url = this.env.SAGE_INTAKE_ICS_URL;
    if (!url) return;
    const res = await fetch(url);
    if (!res.ok) return;
    const now = Date.now();
    try {
      await s.put("busy", busy(await res.text(), now, now + 14 * DAY, (await s.get<string>("tz")) ?? "UTC"));
    } catch {
      await s.delete("busy");
    }
  }
}

export default {
  async fetch(req, env): Promise<Response> {
    const path = new URL(req.url).pathname;
    if (path === "/owner" || path.startsWith("/owner/")) return env.INTAKE.get(env.INTAKE.idFromName("intake")).fetch(req);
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
      SAGE_INTAKE_OWNER_SECRET?: string;
      SAGE_INTAKE_ICS_URL?: string;
      AI: Ai;
      SAGE_INTAKE_TURNSTILE_SECRET?: string;
      SAGE_INTAKE_SESSION_KEY?: string;
    }
  }
}
