import { DurableObject } from "cloudflare:workers";
import { ASKS_PER_48_PER_DAY, ASKS_PER_DAY, addAsk, site48, askStatus, hex, intake, migrate, take } from "./db";
import { owner } from "./owner";
import { ABOUT } from "./about";
import { type Complete, TRIAGE_MODEL, workersAi } from "./model";
import { LIMITS, type Turn, chatTurn, draftReply, openSession } from "./visitor";
import { visitorRoutes } from "./visitor-door";
import { agentDoor } from "./agentdoor";
import { asksAfter, homePull } from "./asks";
import { pushUrgent } from "./notify";
import { fallbackUrgency, triage } from "./triage";
import type { Ask } from "./types";
import { freeSlots, hours, promptLine } from "./calendar";

export const ASKS_PER_LINE_PER_DAY = 3;

// The one Durable Object (db.ts INTAKE_NAME): every ask, approval, session and cap lives in its SQLite.
export class Intake extends DurableObject<Cloudflare.Env> {
  // Test seams: unset, the object uses Workers AI and the owner's about.md.
  complete?: Complete;
  about?: string;

  constructor(ctx: DurableObjectState, env: Cloudflare.Env) {
    super(ctx, env);
    migrate(ctx.storage.sql);
  }
  private model(): Complete {
    return this.complete ?? workersAi(this.env.AI);
  }
  private triageModel(): Complete {
    return this.complete ?? workersAi(this.env.AI, TRIAGE_MODEL);
  }
  // The owner's about.md is a secret, so its private part never lands in git; the repo holds a placeholder.
  aboutMd(): string {
    return this.about ?? this.env.SAGE_INTAKE_ABOUT ?? ABOUT;
  }

  // The MCP door's submit_ask. Null when the line is over its cap. The cap check and the insert are one
  // synchronous step; Sage's urgency judgment and the urgent push come after.
  async submit(a: Omit<Ask, "id" | "createdAt">, line: string, origin: string): Promise<string | null> {
    const sql = this.ctx.storage.sql;
    const now = Date.now();
    // The line's cap first, then its /48's: a capped line must not use up the wider caps.
    const site = site48(line);
    if (
      !take(sql, `ask:${line}`, now, ASKS_PER_LINE_PER_DAY) ||
      (site && !take(sql, `ask:${site}`, now, ASKS_PER_48_PER_DAY)) ||
      !take(sql, "asks:agent", now, ASKS_PER_DAY.agent)
    )
      return null;
    const id = hex(8);
    // Stored at once with the no-model urgency (never urgent), then Sage's judgment: the claim alone never pushes.
    const token = addAsk(sql, { ...a, urgency: fallbackUrgency(a.want), id, createdAt: now });
    const { urgency, spam } = await triage(this.triageModel(), this.aboutMd(), { door: "agent", from: a.from, claimed: a.urgency, text: a.want });
    sql.exec("UPDATE asks SET urgency = ?, spam = ? WHERE id = ? AND status = 'open'", urgency, Number(spam), id);
    // Spam never pushes; the agent still gets its token, as for any ask.
    if (urgency === "urgent" && !spam) await pushUrgent(sql, this.env, origin, id, now);
    return token;
  }
  askStatus(token: string) {
    return askStatus(this.ctx.storage.sql, token);
  }
  // The visitor's return link, by the hash of its token: null over the line's cap, undefined for no ask.
  replyStatus(linkHash: string, line: string, now: number) {
    const sql = this.ctx.storage.sql;
    if (!take(sql, `reply:${line}`, now, LIMITS.replyViewsPerDay)) return null;
    const s = askStatus(sql, linkHash, "reply_hash");
    return s.status === "unknown" ? undefined : s;
  }
  asksAfter(cursor: number) {
    return asksAfter(this.ctx.storage.sql, cursor);
  }

  async fetch(req: Request): Promise<Response> {
    return owner(req, this.ctx.storage.sql, this.env.SAGE_INTAKE_OWNER_SECRET, (id) => this.ensureDraft(id), this.env);
  }

  // Drafts the reply for an open ask that has none yet. Its times come from the Hours line alone; the visitor
  // never sees them unless the owner approves the reply.
  async ensureDraft(id: string): Promise<void> {
    const sql = this.ctx.storage.sql;
    const a = sql.exec("SELECT sender, urgency, body, draft, status FROM asks WHERE id = ?", id).toArray()[0];
    if (!a || a.draft || a.status !== "open") return;
    const about = this.aboutMd();
    const draft = await draftReply(this.model(), about, times(about, Date.now()), {
      sender: String(a.sender), urgency: String(a.urgency), body: String(a.body),
    });
    // Stored only if the ask is still what the model read: a visitor turn during the call changes it.
    sql.exec(
      "UPDATE asks SET draft = ? WHERE id = ? AND draft = '' AND sender = ? AND urgency = ? AND body = ?",
      draft, id, a.sender, a.urgency, a.body,
    );
  }

  openSession(lineHash: string, now: number): string | null {
    return openSession(this.ctx.storage.sql, lineHash, now);
  }
  async chat(sid: string, text: string, now: number, origin: string): Promise<Turn> {
    const sql = this.ctx.storage.sql;
    const about = this.aboutMd();
    return chatTurn(sql, { sid, text, now }, {
      complete: this.model(),
      triage: this.triageModel(),
      about,
      onUrgent: (id) => pushUrgent(sql, this.env, origin, id, now),
      owner: this.env.SAGE_INTAKE_OWNER_NAME?.trim().slice(0, 80) || undefined,
    });
  }
}

// Up to 3 working days of the next 7, from the about.md Hours line. No calendar: the owner's stays home.
function times(about: string, now: number): string {
  const h = hours(about);
  return h ? promptLine(freeSlots([], { from: now, days: 7, tz: h.tz, hours: h.hours, minutes: 30, max: 3 }), h.tz) : "";
}

export default {
  async fetch(req, env, ctx): Promise<Response> {
    const path = new URL(req.url).pathname;
    if (path === "/mcp") return agentDoor(req, env, ctx);
    // On purpose before /owner/*: this exact path is the home pull, bearer token only, and the owner's
    // cookie never opens it. Every other /owner path is the owner's pages, cookie only (test/v1.test.ts).
    if (path === "/owner/asks") return homePull(req, env);
    if (path === "/owner" || path.startsWith("/owner/")) return intake(env).fetch(req);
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
      AI: Ai;
      SAGE_INTAKE_TURNSTILE_SECRET?: string;
      SAGE_INTAKE_SESSION_KEY?: string;
      SAGE_INTAKE_HOME_TOKEN?: string;
      SAGE_INTAKE_VAPID_PRIVATE?: string;
      SAGE_INTAKE_OWNER_NAME?: string;
      SAGE_INTAKE_ABOUT?: string;
    }
  }
}
