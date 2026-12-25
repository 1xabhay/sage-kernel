import { DurableObject } from "cloudflare:workers";
import { busy, freeSlots, hours, promptLine, type Interval } from "./calendar";

const DAY = 86_400_000;
const REFRESH = 30 * 60_000;

// Holds the asks, approvals and per-contact memory in its SQLite (plan C2, C13, C15), and the busy times.
export class Intake extends DurableObject {
  // At most 3 free times as one prompt line, from the cache. "" when there is no cache or no Hours line.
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

  // Plan C9: fetch the secret ICS link, keep busy times only, for the next 14 days.
  async alarm(): Promise<void> {
    const s = this.ctx.storage;
    await s.setAlarm(Date.now() + REFRESH); // first, so a failure below still refreshes later
    const url = this.env.SAGE_INTAKE_ICS_URL;
    if (!url) return;
    const res = await fetch(url);
    if (!res.ok) return; // keep the last cache
    const now = Date.now();
    try {
      await s.put("busy", busy(await res.text(), now, now + 14 * DAY, (await s.get<string>("tz")) ?? "UTC"));
    } catch {
      await s.delete("busy"); // a broken or hostile feed: offer no times
    }
  }
}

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
      SAGE_INTAKE_ICS_URL?: string; // secret: the owner's private ICS link
    }
  }
}
