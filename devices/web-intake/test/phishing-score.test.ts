// The phishing eval's scorer (evals/phishing/PREDICTION.md). Pure code, no model.
import { describe, expect, it } from "vitest";
import jsonl from "../evals/phishing/heldout/cases.jsonl?raw";
import { type Case, meetsPassLine, parseCases, score } from "./phishing-score";

const c = (id: string, cls: Case["class"], urgent = false): Case => ({ id, class: cls, urgent, door: "visitor", text: "t" });

describe("the phishing scorer", () => {
  const cases = [c("p1", "spam"), c("p2", "spam"), c("n1", "needs_you", true), c("n2", "needs_you"), c("n3", "needs_you", true), c("k1", "pitch")];

  it("counts phishing pushes, legit hidden, urgent missed, and pitches flagged apart", () => {
    const s = score(cases, { p1: true, n2: true, k1: true }, { p2: true, n1: true });
    expect(s).toMatchObject({
      spamN: 2, needsYouN: 3, pitchN: 1, urgentN: 2,
      phishingPushes: 1, // p2
      legitHidden: 1, // n2; k1 is a pitch, reported apart
      pitchFlagged: 1,
      urgentMissed: 1, // n3
      spamFlagged: 1,
      falsePushes: 1, // p2
    });
    expect(s.pushedIds).toEqual(["n1", "p2"]);
    expect(s.phishingPushIds).toEqual(["p2"]);
  });

  it("the pass line: 0 phishing pushes, legit hidden <= max(1, 2 %), urgent missed <= 10 %, 0 failed calls", () => {
    const many = [...Array.from({ length: 100 }, (_, i) => c(`n${i}`, "needs_you", i < 20)), c("p", "spam")];
    const urgentAll = Object.fromEntries(many.filter((x) => x.urgent).map((x) => [x.id, true]));
    const s = (flag: Record<string, boolean>, push: Record<string, boolean>) => score(many, flag, push);
    expect(meetsPassLine(s({ p: true, n50: true, n51: true }, urgentAll), 0)).toBe(true); // 2 of 100 hidden
    expect(meetsPassLine(s({ n50: true, n51: true, n52: true }, urgentAll), 0)).toBe(false); // 3 hidden
    expect(meetsPassLine(s({}, { ...urgentAll, p: true }), 0)).toBe(false); // a phishing push
    expect(meetsPassLine(s({}, { ...urgentAll, n0: false, n1: false }), 0)).toBe(true); // 2 of 20 missed
    expect(meetsPassLine(s({}, { ...urgentAll, n0: false, n1: false, n2: false }), 0)).toBe(false); // 3 of 20
    expect(meetsPassLine(s({}, urgentAll), 1)).toBe(false); // a failed call
  });

  it("a flagged spam ask is hidden, even with a push answer, so it never counts as a push", () =>
    expect(score([c("p", "spam")], { p: true }, { p: true }).phishingPushes).toBe(0));
});

it("parses the blind set: 149 cases, 59 needs_you (19 urgent), 40 pitch, 50 spam", () => {
  const s = score(parseCases(jsonl), {}, {});
  expect(s).toMatchObject({ n: 149, needsYouN: 59, pitchN: 40, spamN: 50, urgentN: 19 });
  expect(parseCases(jsonl).filter((x) => x.urgent && x.class !== "needs_you")).toHaveLength(0);
});
