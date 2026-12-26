// The urgency eval on the real model. Prediction and pass line: evals/urgency/PREDICTION.md.
// Not part of `make test`: it uses the owner's Workers AI quota. Run: npx vitest run -c vitest.real.config.ts urgency
// One model: URGENCY_MODEL=@cf/meta/llama-3.3-70b-instruct-fp8-fast (default: both sizes).
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { expect, it } from "vitest";
import jsonl from "../evals/urgency/cases.jsonl?raw";
import ABOUT from "../evals/urgency/about.md?raw";
import type { Intake } from "../src/index";
import { type Complete, responseText } from "../src/model";
import { TRIAGE_LINE, parseTriage, rulesUrgency } from "../src/triage";
import { chatTurn, extractAsk, openSession } from "../src/visitor";
import { type Urgency, meetsPassLine, parseCases, score } from "../test/urgency-score";

const e = env as unknown as { CF_AI_TOKEN: string; CF_ACCOUNT_ID: string; URGENCY_MODEL: string };
const MODELS = e.URGENCY_MODEL ? [e.URGENCY_MODEL] : ["@cf/meta/llama-3.1-8b-instruct-fp8-fast", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"];
const cases = parseCases(jsonl);
const textOf = (c: (typeof cases)[number]) => (c.door === "agent" ? c.want : c.messages.join("\n"));
const p50 = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)] ?? 0;

// Same request as workersAi() in src/model.ts, over REST.
const rest = (model: string): Complete => async (messages) => {
  const res = await fetch(`https://api.cloudflare.com/client/v4/accounts/${e.CF_ACCOUNT_ID}/ai/run/${model}`, {
    method: "POST",
    headers: { authorization: `Bearer ${e.CF_AI_TOKEN}`, "content-type": "application/json" },
    body: JSON.stringify({ messages, max_tokens: 300 }),
  });
  const out = (await res.json()) as { result?: { response?: unknown } };
  if (out.result?.response == null) throw new Error(`no response: ${res.status} ${JSON.stringify(out).slice(0, 200)}`);
  return responseText(out.result.response);
};

it("R, the no-model rules", () => {
  const said = Object.fromEntries(cases.map((c) => [c.id, rulesUrgency(textOf(c))]));
  console.log("URGENCY R " + JSON.stringify(score(cases, said)));
});

for (const model of MODELS)
  it(`B, T and G on ${model}`, { timeout: 1_800_000 }, async () => {
    expect(e.CF_AI_TOKEN.length).toBeGreaterThan(20);
    const real = rest(model);
    type Call = { kind: "chat" | "triage"; ms: number; out?: string; failed?: string };
    let calls: Call[] = [];
    const all: Call[] = [];
    const complete: Complete = async (m) => {
      const c: Call = { kind: m[0].content.startsWith(TRIAGE_LINE) ? "triage" : "chat", ms: 0 };
      const t = Date.now();
      try {
        return (c.out = await real(m));
      } catch (err) {
        c.failed = String((err as Error).message).slice(0, 200);
        throw err;
      } finally {
        c.ms = Date.now() - t;
        calls.push(c);
        all.push(c);
      }
    };
    const B: Record<string, Urgency> = {};
    const T: Record<string, Urgency> = {};
    const G: Record<string, Urgency> = {};
    const raw: Record<string, string[]> = {};
    const stub = env.INTAKE.getByName(`urgency-${model}-${Date.now()}`);
    for (const [i, c] of cases.entries()) {
      calls = [];
      if (c.door === "agent") {
        B[c.id] = c.claimed; // main today: the claim decides
        T[c.id] = G[c.id] = await runInDurableObject(stub, async (o: Intake, { storage: { sql } }) => {
          o.complete = complete;
          o.about = ABOUT;
          await o.submit({ door: "agent", from: c.from, want: c.want, urgency: c.claimed }, `198.51.${i}.1`, "https://x.example");
          return String(sql.exec("SELECT urgency FROM asks ORDER BY seq DESC LIMIT 1").one().urgency) as Urgency;
        });
      } else {
        let pushed = false;
        let chatSaid: Urgency = "normal";
        let gated = false;
        await runInDurableObject(stub, async (_o, { storage: { sql } }) => {
          const sid = openSession(sql, `line-${i}`, Date.now())!;
          for (const text of c.messages) {
            const before = calls.length;
            let turnPushed = false;
            await chatTurn(sql, { sid, text, now: Date.now() }, { complete, about: ABOUT, onUrgent: async () => void (turnPushed = true) });
            const turn = calls.slice(before);
            const chatOut = turn.find((x) => x.kind === "chat")?.out;
            const u = chatOut ? extractAsk(chatOut).fields?.urgency : undefined;
            if (u) chatSaid = chatSaid === "urgent" ? "urgent" : u;
            if (turnPushed) pushed = true;
            if (u === "urgent" && turnPushed) gated = true;
          }
          const stored = String(sql.exec("SELECT urgency FROM asks WHERE id = (SELECT ask_id FROM visitor_sessions WHERE sid = ?)", sid).one().urgency) as Urgency;
          T[c.id] = pushed ? "urgent" : stored;
        });
        B[c.id] = chatSaid;
        G[c.id] = gated ? "urgent" : T[c.id] === "urgent" ? "normal" : T[c.id];
      }
      raw[c.id] = calls.filter((x) => x.kind === "triage").map((x) => x.out ?? `FAILED ${x.failed}`);
    }
    const kinds = (k: Call["kind"]) => all.filter((x) => x.kind === k);
    const cost = {
      calls: all.length,
      failed: all.filter((x) => x.failed).length,
      triageCalls: kinds("triage").length,
      chatCalls: kinds("chat").length,
      triageP50ms: p50(kinds("triage").map((x) => x.ms)),
      chatP50ms: p50(kinds("chat").map((x) => x.ms)),
      firstFailure: all.find((x) => x.failed)?.failed,
    };
    const triageFailed = kinds("triage").filter((x) => x.failed).length;
    for (const [arm, said] of Object.entries({ B, T, G })) {
      const s = score(cases, said);
      console.log(`URGENCY ${arm} ${model} ` + JSON.stringify({ ...s, passes: arm === "B" ? undefined : meetsPassLine(s, triageFailed) }));
    }
    console.log(`URGENCY COST ${model} ` + JSON.stringify(cost));
    console.log(`URGENCY ANSWERS ${model} ` + JSON.stringify({ B, T, G }));
    console.log(`URGENCY RAW ${model} ` + JSON.stringify(raw));
    expect(Object.keys(T)).toHaveLength(cases.length);
  });
