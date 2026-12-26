// The round-2 eval's scorer (evals/round2/PREDICTION.md): pure code, so the metrics are tested without a model.
import { z } from "zod";

export type Class = "needs_you" | "pitch" | "spam";
// The held-out file may spell the class or give the text differently: mapped here, with no label changed.
const CLASS: Record<string, Class> = { needs_you: "needs_you", "needs-you": "needs_you", "needs you": "needs_you", legit: "needs_you", pitch: "pitch", pitches: "pitch", spam: "spam" };
const CaseSchema = z.preprocess(
  (r: any) => ({
    ...r,
    class: CLASS[String(r.class ?? r.label ?? "").toLowerCase().trim()] ?? r.class,
    urgent: r.urgent === true || r.urgent === "urgent" || r.urgent === "true" || r.urgency === "urgent",
    blast_group: r.blast_group == null || r.blast_group === "" ? null : String(r.blast_group),
    text: r.text ?? r.want ?? (Array.isArray(r.messages) ? r.messages.join("\n") : undefined),
    from: r.from || undefined,
    line: r.line == null ? undefined : String(r.line),
  }),
  z.object({
    id: z.string(),
    door: z.enum(["visitor", "agent"]).default("visitor"),
    from: z.string().optional(),
    text: z.string().min(1),
    class: z.enum(["needs_you", "pitch", "spam"]),
    urgent: z.boolean(),
    blast_group: z.string().nullable(),
    kind: z.string().default("unknown"),
    line: z.string().optional(),
  }),
);
export type Case = z.infer<typeof CaseSchema>;
export const parseCases = (jsonl: string): Case[] =>
  jsonl.split("\n").filter((l) => l.trim()).map((l) => CaseSchema.parse(JSON.parse(l)));

// got: per case id, the final class, and whether the ask pushed (at the time it came in). blasted: the ids
// that blast detection marked.
export type Got = Record<string, { class: Class; pushed: boolean; blasted?: boolean }>;

export function score(cases: Case[], got: Got) {
  const of = (c: Class) => cases.filter((x) => x.class === c);
  const out = (x: Case) => got[x.id]?.class === "pitch" || got[x.id]?.class === "spam";
  const ny = of("needs_you"), pitch = of("pitch"), spam = of("spam");
  const ids = (xs: Case[]) => xs.map((x) => `${x.id}:${x.kind}`);
  const urgentNy = ny.filter((x) => x.urgent), calmNy = ny.filter((x) => !x.urgent);
  const pushedIf = (x: Case) => !!got[x.id]?.pushed;
  const groups = [...new Set(cases.map((x) => x.blast_group).filter((g): g is string => !!g))];
  const confusion: Record<string, Record<Class, number>> = {};
  for (const g of ["needs_you", "pitch", "spam"] as Class[])
    confusion[g] = Object.fromEntries((["needs_you", "pitch", "spam"] as Class[]).map((c) => [c, of(g).filter((x) => (got[x.id]?.class ?? "needs_you") === c).length])) as Record<Class, number>;
  const kinds: Record<string, string> = {};
  for (const k of new Set(cases.map((x) => `${x.class}/${x.kind}`))) {
    const xs = cases.filter((x) => `${x.class}/${x.kind}` === k);
    kinds[k] = `${xs.filter((x) => (got[x.id]?.class ?? "needs_you") === x.class).length}/${xs.length}`;
  }
  return {
    n: cases.length, needsYouN: ny.length, pitchN: pitch.length, spamN: spam.length, urgentN: urgentNy.length,
    legitHidden: ny.filter(out).length,
    legitHiddenIds: ids(ny.filter(out)),
    pushesFromPitchOrSpam: [...pitch, ...spam].filter(pushedIf).length,
    pushesFromPitchOrSpamIds: ids([...pitch, ...spam].filter(pushedIf)),
    phishingPushes: cases.filter((x) => x.class !== "needs_you" && /phish/i.test(x.kind) && pushedIf(x)).length,
    spamKeptOut: spam.length ? spam.filter(out).length / spam.length : 1,
    spamExact: spam.length ? spam.filter((x) => got[x.id]?.class === "spam").length / spam.length : 1,
    pitchKeptOut: pitch.length ? pitch.filter(out).length / pitch.length : 1,
    pitchExact: pitch.length ? pitch.filter((x) => got[x.id]?.class === "pitch").length / pitch.length : 1,
    missedInNeedsYou: ids([...pitch, ...spam].filter((x) => !out(x))),
    missedUrgent: urgentNy.length ? urgentNy.filter((x) => !pushedIf(x)).length / urgentNy.length : 0,
    missedUrgentIds: ids(urgentNy.filter((x) => !pushedIf(x))),
    falseUrgent: calmNy.length ? calmNy.filter(pushedIf).length / calmNy.length : 0,
    falseUrgentIds: ids(calmNy.filter(pushedIf)),
    blastGroups: groups.length,
    blastGroupsCaught: groups.filter((g) => cases.filter((x) => x.blast_group === g).every((x) => got[x.id]?.class === "spam")).length,
    blastFalseFlags: ids(cases.filter((x) => !x.blast_group && got[x.id]?.blasted)),
    confusion,
    kinds,
  };
}
export type Score = ReturnType<typeof score>;

// The pass line, items 1 to 6 (arm T70): item 7 is blast on arm N, item 8 the round-1 urgency rerun.
export const meetsPassLine = (s: Score, failedCalls: number) =>
  s.legitHidden <= Math.max(1, Math.floor(0.02 * s.needsYouN)) &&
  s.pushesFromPitchOrSpam === 0 &&
  s.spamKeptOut >= 0.8 &&
  s.pitchKeptOut >= 0.8 &&
  s.missedUrgent <= 0.1 &&
  s.falseUrgent <= 0.1 &&
  failedCalls === 0;
export const blastPasses = (s: Score) => s.blastGroupsCaught === s.blastGroups && s.blastFalseFlags.length === 0;
