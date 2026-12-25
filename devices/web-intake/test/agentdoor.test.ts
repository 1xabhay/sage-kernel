import { afterEach, describe, expect, it, vi } from "vitest";
import { BASE, mcp, pull, submit } from "./helpers";

afterEach(() => vi.restoreAllMocks());

describe("agent door (MCP)", () => {
  it("lists exactly submit_ask and get_status", async () => {
    const r = await mcp("tools/list", {});
    expect(r.result.tools.map((t: { name: string }) => t.name).sort()).toEqual(["get_status", "submit_ask"]);
  });

  it("submit_ask returns a 128-bit token, and get_status reads it", async () => {
    const r = await submit({ from: "Acme scheduling bot", want: "a call", urgency: "normal" }, "198.51.100.10");
    const token = r.content[0].text;
    expect(token).toMatch(/^[0-9a-f]{32}$/);
    const s = await mcp("tools/call", { name: "get_status", arguments: { token } });
    expect(s.result.content[0].text).toBe("new");
    const u = await mcp("tools/call", { name: "get_status", arguments: { token: "0".repeat(32) } });
    expect(u.result.content[0].text).toBe("unknown");
  });

  it("the home pull shows the agent as 'claims to be', and never the token", async () => {
    const token = (await submit({ from: "Bob's agent", want: "intro to Ann", urgency: "low" }, "198.51.100.11"))
      .content[0].text;
    const rows = (await (await pull()).json()) as { asks: Record<string, unknown>[] };
    const row = rows.asks.find((a) => a.want === "intro to Ann")!;
    expect(row.door).toBe("agent");
    expect(row.shownAs).toBe("claims to be Bob's agent");
    expect(JSON.stringify(rows)).not.toContain(token);
  });

  it("caps 3 asks per IP per day; another IP still gets in", async () => {
    const ask = { from: "spam bot", want: "buy", urgency: "low" };
    for (let i = 0; i < 3; i++) expect((await submit(ask, "203.0.113.7")).isError).toBeFalsy();
    const fourth = await submit(ask, "203.0.113.7");
    expect(fourth.isError).toBe(true);
    expect(fourth.content[0].text).not.toMatch(/^[0-9a-f]{32}$/);
    expect((await submit(ask, "203.0.113.8")).isError).toBeFalsy();
  });

  it("refuses an unknown urgency and an over-long ask", async () => {
    const bad = await mcp("tools/call", {
      name: "submit_ask",
      arguments: { from: "x", want: "y", urgency: "now!!" },
    }, "198.51.100.12");
    expect(bad.error ?? bad.result.isError).toBeTruthy();
    const long = await submit({ from: "x", want: "y".repeat(2001), urgency: "low" }, "198.51.100.12");
    expect(long.isError).toBe(true);
  });
});

describe("ntfy push (C4, C5, D1)", () => {
  it("an urgent ask sends one push: no visitor text, no token, a view action to the owner page", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}"));
    const token = (await submit({ from: "SECRET-SENDER", want: "SECRET-WANT", urgency: "urgent" }, "198.51.100.20"))
      .content[0].text;
    expect(spy).toHaveBeenCalledTimes(1);
    const req = new Request(spy.mock.calls[0][0] as RequestInfo, spy.mock.calls[0][1]);
    expect(req.url).toBe("https://ntfy.sh/");
    expect(req.method).toBe("POST");
    const raw = await req.text();
    for (const leak of ["SECRET-SENDER", "SECRET-WANT", token]) expect(raw).not.toContain(leak);
    const body = JSON.parse(raw);
    expect(body.topic).toBe("test-topic-not-a-secret");
    expect(body.message).toMatch(/^Urgent ask #[0-9a-f]+$/);
    const id = body.message.split("#")[1];
    expect(body.actions).toEqual([{ action: "view", label: "Open", url: `${BASE}/owner/ask/${id}` }]);
    expect(body.actions.some((a: { action: string }) => a.action === "http")).toBe(false);
  });

  it("a non-urgent ask sends nothing", async () => {
    const spy = vi.spyOn(globalThis, "fetch");
    await submit({ from: "x", want: "y", urgency: "normal" }, "198.51.100.21");
    expect(spy).not.toHaveBeenCalled();
  });

  it("a failed push still keeps the ask", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("ntfy down"));
    const r = await submit({ from: "x", want: "kept although ntfy is down", urgency: "urgent" }, "198.51.100.22");
    expect(r.content[0].text).toMatch(/^[0-9a-f]{32}$/);
    vi.restoreAllMocks();
    const rows = (await (await pull()).json()) as { asks: { want: string }[] };
    expect(rows.asks.some((a) => a.want === "kept although ntfy is down")).toBe(true);
  });
});

describe("home pull GET /owner/asks", () => {
  it("is 401 with no token, a wrong token, or a short prefix of the token", async () => {
    expect((await pull(0, {})).status).toBe(401);
    expect((await pull(0, { authorization: "Bearer wrong" })).status).toBe(401);
    expect((await pull(0, { authorization: "Bearer test-home" })).status).toBe(401);
  });

  it("pages with a cursor: only asks after it", async () => {
    await submit({ from: "p", want: "page-1", urgency: "low" }, "198.51.100.30");
    const first = (await (await pull()).json()) as { asks: unknown[]; cursor: number };
    await submit({ from: "p", want: "page-2", urgency: "low" }, "198.51.100.30");
    const next = (await (await pull(first.cursor)).json()) as { asks: { want: string }[]; cursor: number };
    expect(next.asks.map((a) => a.want)).toEqual(["page-2"]);
    expect(next.cursor).toBeGreaterThan(first.cursor);
  });
});
