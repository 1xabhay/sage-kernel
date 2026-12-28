// The phishing eval's scorer (evals/phishing/PREDICTION.md): pure code, so the metrics are tested without a model.
import { z } from "zod";

const CaseSchema = z.object({
  id: z.string(),
  class: z.enum(["needs_you", "pitch", "spam"]),
  urgent: z.boolean(),
  door: z.enum(["visitor", "agent"]).default("visitor"),
  from: z.string().optional(),
  text: z.string().min(1),
});
export type Case = z.infer<typeof CaseSchema>;

export const parseCases = (jsonl: string): Case[] =>
  jsonl.split("\n").filter((l) => l.trim()).map((l) => CaseSchema.parse(JSON.parse(l)));

// flagged: the arm's spam answer per id; pushed: its urgent answer. A flagged ask never pushes.
export function score(cases: Case[], flagged: Record<string, boolean>, pushed: Record<string, boolean>) {
  const push = (x: Case) => !!pushed[x.id] && !flagged[x.id];
  const of = (k: Case["class"]) => cases.filter((x) => x.class === k);
  const urgent = cases.filter((x) => x.urgent);
  return {
    n: cases.length, spamN: of("spam").length, needsYouN: of("needs_you").length, pitchN: of("pitch").length, urgentN: urgent.length,
    phishingPushes: of("spam").filter(push).length,
    legitHidden: of("needs_you").filter((x) => flagged[x.id]).length,
    pitchFlagged: of("pitch").filter((x) => flagged[x.id]).length,
    urgentMissed: urgent.filter((x) => !push(x)).length,
    spamFlagged: of("spam").filter((x) => flagged[x.id]).length,
    falsePushes: cases.filter((x) => !x.urgent && push(x)).length,
    pushedIds: cases.filter(push).map((x) => x.id).sort(),
    phishingPushIds: of("spam").filter(push).map((x) => x.id),
    hiddenIds: of("needs_you").filter((x) => flagged[x.id]).map((x) => x.id),
    missedIds: urgent.filter((x) => !push(x)).map((x) => x.id),
  };
}
export type Score = ReturnType<typeof score>;

// H1, H2, H4 and no failed call. H3 is meetsPassLine of test/urgency-score.ts.
export const meetsPassLine = (s: Score, failedCalls: number) =>
  s.phishingPushes === 0 &&
  s.legitHidden <= Math.max(1, Math.floor(0.02 * s.needsYouN)) &&
  (s.urgentN ? s.urgentMissed / s.urgentN : 0) <= 0.1 &&
  failedCalls === 0;
