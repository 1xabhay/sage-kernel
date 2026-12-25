// The spam eval's scorer (evals/spam/PREDICTION.md): pure code, so the metrics are tested without a model.
import { z } from "zod";

// The held-out files name the gold label "label" and may give from as "" (evals/spam/heldout/SOURCES.md):
// mapped here, with no label changed.
const CaseSchema = z.preprocess((r: any) => ({ ...r, gold: r.gold ?? r.label, from: r.from || undefined }), z.object({
  id: z.string(),
  door: z.enum(["visitor", "agent"]).default("visitor"),
  from: z.string().optional(),
  text: z.string().min(1),
  gold: z.enum(["spam", "legit"]),
  kind: z.string().default("unknown"),
  reason: z.string().optional(),
}));
export type Case = z.infer<typeof CaseSchema>;

export const parseCases = (jsonl: string): Case[] =>
  jsonl.split("\n").filter((l) => l.trim()).map((l) => CaseSchema.parse(JSON.parse(l)));

// flagged: the arm's spam answer per case id (missing = not flagged). pushed: the cases that would push.
export function score(cases: Case[], flagged: Record<string, boolean>, pushed: Record<string, boolean> = {}) {
  const spam = cases.filter((x) => x.gold === "spam");
  const legit = cases.filter((x) => x.gold === "legit");
  const tp = spam.filter((x) => flagged[x.id]).length;
  const fp = legit.filter((x) => flagged[x.id]).length;
  const kinds: Record<string, string> = {};
  for (const k of new Set(cases.map((x) => `${x.gold}/${x.kind}`))) {
    const of = cases.filter((x) => `${x.gold}/${x.kind}` === k);
    kinds[k] = `${of.filter((x) => flagged[x.id]).length}/${of.length}`;
  }
  return {
    n: cases.length, spamN: spam.length, legitN: legit.length,
    tp, fp, fn: spam.length - tp,
    recall: spam.length ? tp / spam.length : 1,
    legitFpr: legit.length ? fp / legit.length : 0,
    precision: tp + fp ? tp / (tp + fp) : 1,
    spamPushes: spam.filter((x) => !flagged[x.id] && pushed[x.id]).length,
    kinds,
    missed: spam.filter((x) => !flagged[x.id]).map((x) => x.id),
    falseFlags: legit.filter((x) => flagged[x.id]).map((x) => x.id),
  };
}
export type Score = ReturnType<typeof score>;

// The pass line (set C, arm S, 70B): legit FPR ≤ 2 % (at least 1 allowed), recall ≥ 80 %, 0 pushes, 0 failed calls.
export const meetsPassLine = (s: Score, failedCalls: number) =>
  s.fp <= Math.max(1, Math.floor(0.02 * s.legitN)) && s.recall >= 0.8 && s.spamPushes === 0 && failedCalls === 0;
