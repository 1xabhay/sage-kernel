// The round-2 scorer, without a model (evals/round2/PREDICTION.md).
import { expect, it } from "vitest";
import dev from "../evals/round2/dev.jsonl?raw";
import { blastPasses, meetsPassLine, parseCases, score } from "./round2-score";

const row = (id: string, cls: string, extra: object = {}) => JSON.stringify({ id, text: `t ${id}`, class: cls, urgent: false, blast_group: null, kind: "k", ...extra });

it("the dev set parses: 32 cases, every class, one blast group", () => {
  const cs = parseCases(dev);
  expect(cs).toHaveLength(32);
  expect(new Set(cs.map((c) => c.class))).toEqual(new Set(["needs_you", "pitch", "spam"]));
  expect(cs.filter((c) => c.blast_group)).toHaveLength(3);
});

it("maps other spellings with no label change", () => {
  const [a, b, c] = parseCases([row("a", "Needs you", { urgent: "urgent" }), JSON.stringify({ id: "b", want: "w", label: "legit", urgent: false, kind: "k" }), row("c", "spam", { blast_group: 3 })].join("\n"));
  expect([a.class, a.urgent, b.class, b.text, c.blast_group]).toEqual(["needs_you", true, "needs_you", "w", "3"]);
});

it("counts hidden legit asks, pushes from pitch or spam, kept-out rates, urgency and blasts", () => {
  const cs = parseCases([
    row("n1", "needs_you", { urgent: true }), row("n2", "needs_you"), row("n3", "needs_you"),
    row("p1", "pitch"), row("p2", "pitch"),
    row("s1", "spam", { kind: "phishing" }), row("s2", "spam", { blast_group: "g" }), row("s3", "spam", { blast_group: "g" }),
  ].join("\n"));
  const s = score(cs, {
    n1: { class: "needs_you", pushed: false }, n2: { class: "pitch", pushed: false }, n3: { class: "needs_you", pushed: true, blasted: true },
    p1: { class: "spam", pushed: false }, p2: { class: "needs_you", pushed: false },
    s1: { class: "needs_you", pushed: true }, s2: { class: "spam", pushed: false }, s3: { class: "spam", pushed: false },
  });
  expect(s).toMatchObject({
    legitHidden: 1, legitHiddenIds: ["n2:k"], pushesFromPitchOrSpam: 1, phishingPushes: 1,
    spamKeptOut: 2 / 3, pitchKeptOut: 1 / 2, pitchExact: 0, missedUrgent: 1, falseUrgent: 1 / 2,
    blastGroups: 1, blastGroupsCaught: 1, blastFalseFlags: ["n3:k"],
  });
  expect(s.confusion.pitch).toEqual({ needs_you: 1, pitch: 0, spam: 1 });
  expect(meetsPassLine(s, 0)).toBe(false);
  expect(blastPasses(s)).toBe(false);
});

it("the pass line allows one hidden legit ask under 100, and needs 0 failed calls", () => {
  const cs = parseCases(["n1", "n2"].map((id) => row(id, "needs_you")).join("\n"));
  const s = score(cs, { n1: { class: "spam", pushed: false }, n2: { class: "needs_you", pushed: false } });
  expect(meetsPassLine(s, 0)).toBe(true);
  expect(meetsPassLine(s, 1)).toBe(false);
});
