import { DurableObject } from "cloudflare:workers";
import { ASKS_PER_48_PER_DAY, ASKS_PER_DAY, addAsk, site48, askStatus, hex, intake, markBlast, migrate, purgeBlasts, take } from "./db";
import { owner } from "./owner";
import { ABOUT } from "./about";
import { type Complete, TRIAGE_MODEL, workersAi } from "./model";
import { LIMITS, type Turn, chatTurn, draftReply, openSession } from "./visitor";
import { visitorRoutes } from "./visitor-door";
import { agentDoor } from "./agentdoor";
import { asksAfter, homePull } from "./asks";
import { pushUrgent } from "./notify";
import { fallbackUrgency, triage } from "./triage";
import { send } from "./effects";
import type { Ask } from "./types";
import { busy, freeSlots, hours, promptLine, type Interval } from "./calendar";

const DAY = 86_400_000;
const REFRESH = 30 * 60_000;
// The busy times, the time they were read, and the end of the window they cover.
type Cache = { busy: Interval[]; fetchedAt: number; to: number };
// A cache older than this is not trusted: the reads since have failed (host down, CPU cut).
const STALE = 3 * REFRESH;
// The calendar host says the link is wrong or gone: the cache is dropped at once.
const GONE = new Set([401, 403, 404, 410]);
export const ASKS_PER_LINE_PER_DAY = 3;

// The one Durable Object (db.ts INTAKE_NAME): every ask, approval, session and cap lives in its SQLite.
export class Intake extends DurableObject<Cloudflare.Env> {
  // Test seams: unset, the object uses Workers AI, the owner's about.md and the ICS URL secret.
  complete?: Complete;
  about?: string;
  icsUrl?: string;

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
  // blastSite: siteKey() of the caller, for blasts; null turns blast detection off for this ask.
  async submit(a: Omit<Ask, "id" | "createdAt">, line: string, origin: string, blastSite: string | null = null): Promise<string | null> {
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
    const t = await triage(this.triageModel(), this.aboutMd(), { door: "agent", from: a.from, claimed: a.urgency, text: a.want });
    sql.exec("UPDATE asks SET urgency = ?, class = ? WHERE id = ? AND status = 'open'", t.urgency, t.class, id);
    await markBlast(sql, id, blastSite, a.want, now);
    // Pitch and spam never push; a blast never overrides needs_you and urgent. The agent still gets its token.
    if (t.urgency === "urgent" && t.class === "needs_you") await pushUrgent(sql, this.env, origin, id, now);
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

  // Drafts the reply for an open ask that has none yet, with the same free slots the visitor sees.
  async ensureDraft(id: string): Promise<void> {
    const sql = this.ctx.storage.sql;
    const a = sql.exec("SELECT sender, urgency, body, draft, status FROM asks WHERE id = ?", id).toArray()[0];
    if (!a || a.draft || a.status !== "open") return;
    const about = this.aboutMd();
    const draft = await draftReply(this.model(), about, await this.calendar(about), {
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
  async chat(sid: string, text: string, now: number, origin: string, site: string | null = null): Promise<Turn> {
    const sql = this.ctx.storage.sql;
    const about = this.aboutMd();
    return chatTurn(sql, { sid, text, now }, {
      complete: this.model(),
      triage: this.triageModel(),
      about,
      slots: await this.calendar(about),
      onUrgent: (id) => pushUrgent(sql, this.env, origin, id, now),
      owner: this.env.SAGE_INTAKE_OWNER_NAME?.trim().slice(0, 80) || undefined,
      site,
    });
  }

  async calendar(about: string): Promise<string> {
    const h = hours(about);
    if (!h) return "";
    const s = this.ctx.storage;
    if ((await s.get("tz")) !== h.tz) await s.put("tz", h.tz);
    if ((await s.getAlarm()) === null) await s.setAlarm(Date.now());
    const now = Date.now();
    const c = await s.get<Cache>("cal");
    if (!c || now - c.fetchedAt > STALE || now >= c.to) return "";
    const slots = freeSlots(c.busy, { from: now, days: 14, tz: h.tz, hours: h.hours, minutes: 30, max: 3 });
    return promptLine(slots, h.tz);
  }

  // Every 30 minutes. Fails closed: a refused link or no link drops the cache, and the old cache is gone
  // before the new file is read, so a CPU kill mid-parse leaves no cache, not a stale one. A host that is
  // down keeps the cache until it is STALE.
  async alarm(): Promise<void> {
    const s = this.ctx.storage;
    await s.setAlarm(Date.now() + REFRESH);
    purgeBlasts(this.ctx.storage.sql, Date.now());
    const url = this.icsUrl ?? this.env.SAGE_INTAKE_ICS_URL;
    if (!url) return void (await s.delete("cal"));
    let res: Response;
    try {
      res = await send(this.env, url, { method: "GET" });
    } catch {
      return;
    }
    if (GONE.has(res.status)) return void (await s.delete("cal"));
    if (!res.ok) return;
    await s.delete("cal");
    const now = Date.now();
    const to = now + 14 * DAY;
    try {
      await s.put("cal", { busy: busy(await res.text(), now, to, (await s.get<string>("tz")) ?? "UTC"), fetchedAt: now, to });
    } catch {
      // an unreadable file: the cache stays dropped
    }
  }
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
      SAGE_INTAKE_ICS_URL?: string;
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
