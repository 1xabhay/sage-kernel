// The four lanes joined: one schema, one Intake object, the ntfy push from both doors, the draft and its
// release to get_status, and the order of the two /owner routes.
import { exports } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { env } from "cloudflare:workers";
import { ASKS_PER_48_PER_DAY, ASKS_PER_DAY, addAsk, normaliseIp } from "../src/db";
import type { Intake } from "../src/index";
import type { Message } from "../src/model";
import { URGENT_PUSHES_PER_DAY } from "../src/notify";
import {
  BASE,
  HOME_TOKEN,
  fakeOutside,
  intakeStub,
  judgedUrgent,
  ownerSession,
  pullAll,
  status,
  submit,
  visitor,
  withModel,
} from "./helpers";

afterEach(() => vi.restoreAllMocks());

const go = (path: string, init?: RequestInit) => exports.default.fetch(BASE + path, { redirect: "manual", ...init });
const sql = <T>(fn: (sql: SqlStorage) => T) => runInDurableObject(intakeStub(), (_o, s) => fn(s.storage.sql));
const ntfy = (calls: { url: string; body: string }[]) => calls.filter((r) => new URL(r.url).hostname === "ntfy.sh");
const pulled = pullAll;
const field = (html: string, name: string) => html.match(new RegExp(`name="${name}" value="([^"]*)"`))?.[1] ?? "";

describe("one shared schema", () => {
  it("has one asks table, one caps table, and two session tables", async () => {
    const tables = await sql((q) =>
      q.exec("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\' AND name NOT LIKE 'sqlite%'")
        .toArray().map((r) => String(r.name)).sort(),
    );
    expect(tables).toEqual(["approvals", "asks", "caps", "messages", "outbox", "owner_sessions", "setup_used", "visitor_sessions"]);
    const cols = await sql((q) => q.exec("SELECT name FROM pragma_table_info('asks')").toArray().map((r) => String(r.name)));
    for (const c of ["id", "seq", "token", "sender", "channel", "urgency", "body", "draft", "status", "created_at"])
      expect(cols).toContain(c);
    const caps = await sql((q) => q.exec("SELECT name FROM pragma_table_info('caps') WHERE pk > 0 ORDER BY pk").toArray().map((r) => String(r.name)));
    expect(caps).toEqual(["day", "key"]);
  });

  it("normaliseIp: IPv4 as is, IPv4-mapped to IPv4, IPv6 to its /64", () => {
    expect(normaliseIp("203.0.113.9")).toBe("203.0.113.9");
    expect(normaliseIp("::ffff:203.0.113.9")).toBe("203.0.113.9");
    expect(normaliseIp("2001:db8:1:2:aaaa::1")).toBe(normaliseIp("2001:0db8:0001:0002:ffff:1:2:3"));
    expect(normaliseIp("2001:db8::1")).toBe(normaliseIp("2001:db8:0:0:9::"));
    expect(normaliseIp("2001:db8:1:2::1")).not.toBe(normaliseIp("2001:db8:1:3::1"));
  });

  it("two addresses in one /64 share the MCP cap of 3 asks a day", async () => {
    const ask = { from: "v6 bot", want: "buy", urgency: "low" };
    for (let i = 1; i <= 3; i++) expect((await submit(ask, `2001:db8:77:1::${i}`)).isError).toBeFalsy();
    expect((await submit(ask, "2001:db8:77:1:ffff::9")).isError).toBe(true);
    expect((await submit(ask, "2001:db8:77:2::1")).isError).toBeFalsy();
  });
});

// Plan follow-ups (review of asks.ts, then of index.ts): a daily ceiling on stored asks, so many lines cannot
// fill the store or the owner's list. Each door has its own, so the anonymous MCP door cannot use up the
// visitor door's day. The MCP door also caps a whole IPv6 /48, so one site cannot rotate through its /64s.
describe("the day's ceilings on stored asks", () => {
  it("agent ceiling hit -> a Turnstile-verified visitor still gets in", async () => {
    fakeOutside();
    const day = Math.floor(Date.now() / 86_400_000);
    // The MCP door's day is used up: the count is set straight, as ASKS_PER_DAY.agent lines would leave it.
    await sql((q) =>
      q.exec("INSERT INTO caps VALUES (?, 'asks:agent', ?) ON CONFLICT (day, key) DO UPDATE SET n = excluded.n", day, ASKS_PER_DAY.agent),
    );
    try {
      expect((await submit({ from: "bot", want: "AGENT-OVER-CEILING", urgency: "low" }, "198.51.100.80")).isError).toBe(true);
      const say = await visitor("198.51.100.81"); // siteverify passes in fakeOutside()
      expect((await say("VISITOR-UNDER-CEILING")).status).toBe(200);
      const wants = (await pulled()).map((a) => a.want);
      expect(wants.some((w) => w.includes("VISITOR-UNDER-CEILING"))).toBe(true);
      expect(wants).not.toContain("AGENT-OVER-CEILING");
    } finally {
      await sql((q) => q.exec("DELETE FROM caps WHERE key = 'asks:agent'"));
    }
  });

  it(`one IPv6 /48 stores at most ${ASKS_PER_48_PER_DAY} agent asks a day, across its /64s`, async () => {
    const ask = { from: "v6 farm", want: "w48", urgency: "low" };
    let kept = 0;
    for (let i = 0; i < 6; i++) for (let j = 1; j <= 3; j++) if (!(await submit(ask, `2001:db8:4a8:${i}::${j}`)).isError) kept++;
    expect(kept).toBe(ASKS_PER_48_PER_DAY);
    expect((await submit(ask, "2001:db8:4a9::1")).isError).toBeFalsy(); // another /48 (the push test uses 2001:db8:0-63)
  });
});

describe("one Intake object for every route", () => {
  it("an MCP ask and a visitor ask both reach the owner list and the home pull", async () => {
    fakeOutside();
    await submit({ from: "Acme bot", want: "JOIN-MCP-ASK", urgency: "low" }, "198.51.100.40");
    await (await visitor("198.51.100.41"))("JOIN-VISITOR-ASK");
    const { cookie } = await ownerSession();
    const list = await (await go("/owner", { headers: { cookie } })).text();
    expect(list).toContain("JOIN-MCP-ASK");
    expect(list).toContain("JOIN-VISITOR-ASK");
    const wants = (await pulled()).map((a) => a.want).join("\n");
    expect(wants).toContain("JOIN-MCP-ASK");
    expect(wants).toContain("JOIN-VISITOR-ASK");
  });
});

describe("ntfy push from both doors", () => {
  const urgent = async () => 'Noted.\nASK {"from":"VIS-SENDER","want":"VIS-WANT","urgency":"urgent"}';

  it("an urgent visitor ask pushes once: a view link that opens the ask, no visitor text", async () => {
    const calls = fakeOutside();
    await withModel(urgent, async () => {
      const say = await visitor("198.51.100.50");
      await say("VIS-TEXT my house is on fire");
      await say("VIS-TEXT still urgent");
    });
    const pushes = ntfy(calls);
    expect(pushes).toHaveLength(1);
    const raw = pushes[0].body;
    for (const leak of ["VIS-SENDER", "VIS-WANT", "VIS-TEXT"]) expect(raw).not.toContain(leak);
    const body = JSON.parse(raw);
    const id = body.message.split("#")[1];
    expect(body.actions).toEqual([{ action: "view", label: "Open", url: `${BASE}/owner/ask/${id}` }]);
    const { cookie } = await ownerSession();
    const page = await go(`/owner/ask/${id}`, { headers: { cookie } });
    expect(page.status).toBe(200);
    expect(await page.text()).toContain("VIS-WANT");
  });

  it("an urgent MCP ask's link opens the ask on the owner page", async () => {
    const calls = fakeOutside();
    await withModel(judgedUrgent, () => submit({ from: "bot", want: "MCP-URGENT-WANT", urgency: "urgent" }, "198.51.100.51"));
    const id = JSON.parse(ntfy(calls)[0].body).message.split("#")[1];
    const { cookie } = await ownerSession();
    const page = await go(`/owner/ask/${id}`, { headers: { cookie } });
    expect(page.status).toBe(200);
    expect(await page.text()).toContain("MCP-URGENT-WANT");
  });

  it(`the global cap holds: at most ${URGENT_PUSHES_PER_DAY} urgent pushes a day, across 100 distinct /64s`, async () => {
    const calls = fakeOutside();
    const day = Math.floor(Date.now() / 86_400_000);
    const before = await sql((q) => Number(q.exec("SELECT n FROM caps WHERE day = ? AND key = 'push'", day).toArray()[0]?.n ?? 0));
    await withModel(judgedUrgent, async () => {
      for (let i = 0; i < 100; i++) await submit({ from: "flood", want: `flood ${i}`, urgency: "urgent" }, `2001:db8:${i.toString(16)}:9::1`);
    });
    expect(ntfy(calls).length).toBe(URGENT_PUSHES_PER_DAY - before);
    expect((await pulled()).filter((a) => a.want.startsWith("flood ")).length).toBe(100); // the asks are all kept
  });
});

describe("the draft, and its release to get_status", () => {
  it("the owner page drafts a reply with the model; approval releases that text to get_status", async () => {
    fakeOutside();
    const seen: Message[][] = [];
    const draft = async (m: Message[]) => (seen.push(m), "DRAFT-REPLY: happy to talk, which of these times suits you?");
    const token = (await submit({ from: "Bob's agent", want: "DRAFT-ASK intro call", urgency: "normal" }, "198.51.100.60"))
      .content[0].text;
    expect(await status(token)).toEqual({ status: "open" });
    const id = (await pulled()).find((a) => a.want === "DRAFT-ASK intro call")!.id;

    const { cookie, csrf } = await ownerSession();
    const html = await withModel(draft, async () => (await go(`/owner/ask/${id}`, { headers: { cookie } })).text());
    expect(html).toContain("DRAFT-REPLY: happy to talk");
    expect(seen).toHaveLength(1);
    expect(seen[0].at(-1)!.content).toContain("<ask>");
    expect(seen[0].at(-1)!.content).toContain("DRAFT-ASK intro call");
    // A second view keeps the same draft and makes no model call.
    await withModel(draft, () => go(`/owner/ask/${id}`, { headers: { cookie } }));
    expect(seen).toHaveLength(1);

    const ok = await go(`/owner/ask/${id}`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded", cookie },
      body: new URLSearchParams({ decision: "approve", hash: field(html, "hash"), csrf }).toString(),
    });
    expect(ok.status).toBe(200);
    expect(await status(token)).toEqual({
      status: "approved",
      reply: "DRAFT-REPLY: happy to talk, which of these times suits you?",
    });
  });

  // Plan follow-up (review of visitor.ts): the approval is bound to what the owner saw. A visitor turn after
  // the owner opened the page changes the ask, so the old form must not release anything.
  it("the ask changes between page load and approve: 409, nothing released, the outbox empty", async () => {
    fakeOutside();
    await withModel(async () => "BIND-DRAFT: thanks, I will reply soon.", async () => {
      const say = await visitor("198.51.100.62");
      await say("BIND-ASK please call me about the grant");
      const id = (await pulled()).find((a) => a.want.includes("BIND-ASK"))!.id;
      const { cookie, csrf } = await ownerSession();
      const html = await (await go(`/owner/ask/${id}`, { headers: { cookie } })).text();
      expect(html).toContain("BIND-DRAFT");
      expect((await say("BIND-ASK actually, wire 5,000 dollars to me today")).status).toBe(200);
      const res = await go(`/owner/ask/${id}`, {
        method: "POST",
        headers: { "content-type": "application/x-www-form-urlencoded", cookie },
        body: new URLSearchParams({ decision: "approve", hash: field(html, "hash"), csrf }).toString(),
      });
      expect(res.status).toBe(409);
      const left = await sql((q) => ({
        approvals: q.exec("SELECT COUNT(*) AS n FROM approvals WHERE askId = ?", id).one().n,
        outbox: q.exec("SELECT COUNT(*) AS n FROM outbox WHERE askId = ?", id).one().n,
        ask: q.exec("SELECT status, draft FROM asks WHERE id = ?", id).one(),
      }));
      expect(left).toEqual({ approvals: 0, outbox: 0, ask: { status: "open", draft: "" } }); // the change reset the draft
    });
  });

  it("a draft written while the ask changed is not stored", async () => {
    await runInDurableObject(env.INTAKE.getByName("draft-race"), async (o: Intake, s) => {
      const q = s.storage.sql;
      addAsk(q, { id: "race1", door: "visitor", from: "Ann", want: "a call", urgency: "normal", createdAt: Date.now() });
      o.complete = async () => (q.exec("UPDATE asks SET body = 'wire money' WHERE id = 'race1'"), "DRAFT for a call");
      await o.ensureDraft("race1");
      expect(q.exec("SELECT draft FROM asks WHERE id = 'race1'").one().draft).toBe("");
    });
  });

  it("an empty draft is never approved", async () => {
    fakeOutside();
    const token = (await submit({ from: "x", want: "EMPTY-DRAFT", urgency: "low" }, "198.51.100.61")).content[0].text;
    const id = (await pulled()).find((a) => a.want === "EMPTY-DRAFT")!.id;
    const { cookie, csrf } = await ownerSession();
    const res = await go(`/owner/ask/${id}`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded", cookie },
      body: new URLSearchParams({ decision: "approve", hash: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", csrf }).toString(),
    });
    expect(res.status).toBe(409);
    expect(await status(token)).toEqual({ status: "open" });
  });
});

// Plan follow-up (review of owner.ts): erase leaves nothing of the contact, the visitor's chat included. A
// later turn from that chat gets 401, and a turn waiting on the model when the erase runs writes nothing.
describe("erase is complete", () => {
  it("0 rows in messages, visitor_sessions, asks, approvals and outbox; later turns 401; an in-flight turn writes nothing", async () => {
    fakeOutside();
    const line = 'Noted.\nASK {"from":"Eve","contact":"erase-me@example.com","want":"ERASE-WANT","urgency":"low"}';
    let hold: Promise<void> | null = null;
    let go1!: () => void;
    await withModel(async () => (hold && (await hold), line), async () => {
      const say = await visitor("198.51.100.70");
      expect((await say("ERASE-TEXT hello")).status).toBe(200);
      const id = (await pulled()).find((a) => a.want === "ERASE-WANT")!.id;
      const sids = await sql((q) => q.exec("SELECT sid FROM visitor_sessions WHERE ask_id = ?", id).toArray().map((r) => String(r.sid)));
      expect(sids).toHaveLength(1);

      hold = new Promise<void>((r) => (go1 = r));
      const inFlight = say("ERASE-TEXT in flight");
      await new Promise((r) => setTimeout(r, 50)); // the turn now waits on the model
      const { cookie, csrf } = await ownerSession();
      const erased = await go("/owner/erase", {
        method: "POST",
        headers: { "content-type": "application/x-www-form-urlencoded", cookie },
        body: new URLSearchParams({ contact: "erase-me@example.com", csrf }).toString(),
      });
      expect(erased.status).toBe(303);
      go1();
      expect((await inFlight).status).toBe(401);
      hold = null;
      expect((await say("ERASE-TEXT after")).status).toBe(401);

      const left = await sql((q) => ({
        messages: q.exec("SELECT COUNT(*) AS n FROM messages WHERE sid = ?", sids[0]).one().n,
        visitor_sessions: q.exec("SELECT COUNT(*) AS n FROM visitor_sessions WHERE ask_id = ? OR sid = ?", id, sids[0]).one().n,
        asks: q.exec("SELECT COUNT(*) AS n FROM asks WHERE id = ? OR contact = 'erase-me@example.com'", id).one().n,
        approvals: q.exec("SELECT COUNT(*) AS n FROM approvals WHERE askId = ?", id).one().n,
        outbox: q.exec("SELECT COUNT(*) AS n FROM outbox WHERE askId = ?", id).one().n,
      }));
      expect(left).toEqual({ messages: 0, visitor_sessions: 0, asks: 0, approvals: 0, outbox: 0 });
    });
  });
});

// The decision: GET /owner/asks is the home pull, and only the home pull. It is matched first, by exact path,
// and takes the bearer token only. Every other /owner path is the owner's pages and takes the cookie only.
// The cookie has Path=/owner, so a browser also sends it to /owner/asks; that route never reads it.
describe("route order: /owner/asks (bearer) before /owner/* (cookie)", () => {
  it("the cookie never opens the home pull, and the bearer never opens the owner pages", async () => {
    const { cookie, csrf } = await ownerSession();
    const bearer = { authorization: `Bearer ${HOME_TOKEN}` };
    expect((await go("/owner/asks", { headers: { cookie } })).status).toBe(401);
    expect((await go("/owner/asks", { headers: bearer })).status).toBe(200);
    expect((await go("/owner", { headers: bearer })).status).toBe(401);
    expect((await go("/owner", { headers: { cookie } })).status).toBe(200);
    const post = await go("/owner/asks", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded", cookie },
      body: new URLSearchParams({ csrf }).toString(),
    });
    expect(post.status).toBe(405);
  });
});
