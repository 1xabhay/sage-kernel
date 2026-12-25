// The spam eval's scorer and dev set (evals/spam/PREDICTION.md). Pure code, no model.
import { describe, expect, it } from "vitest";
import jsonl from "../evals/spam/dev.jsonl?raw";
import heldC from "../evals/spam/heldout/cases.jsonl?raw";
import heldP from "../evals/spam/heldout/public-sample.jsonl?raw";
import { type Case, meetsPassLine, parseCases, score } from "./spam-score";

const c = (id: string, gold: Case["gold"], kind = "k"): Case => ({ id, door: "visitor", text: "t", gold, kind });

describe("the spam scorer", () => {
  const cases = [c("s1", "spam", "seo"), c("s2", "spam", "seo"), c("s3", "spam", "scam"), c("l1", "legit"), c("l2", "legit")];

  it("counts recall, legit FPR, precision, pushes and the per-kind breakdown", () => {
    const s = score(cases, { s1: true, s2: true, l1: true }, { s3: true, s1: true });
    expect(s).toMatchObject({ n: 5, spamN: 3, legitN: 2, tp: 2, fp: 1, fn: 1, spamPushes: 1 });
    expect(s.recall).toBeCloseTo(2 / 3);
    expect(s.legitFpr).toBeCloseTo(1 / 2);
    expect(s.precision).toBeCloseTo(2 / 3);
    expect(s.kinds).toEqual({ "spam/seo": "2/2", "spam/scam": "0/1", "legit/k": "1/2" });
    expect(s.missed).toEqual(["s3"]);
    expect(s.falseFlags).toEqual(["l1"]);
  });

  it("a flagged spam ask never counts as a push; a missing answer is not flagged", () => {
    expect(score(cases, { s1: true }, { s1: true }).spamPushes).toBe(0);
    expect(score(cases, {})).toMatchObject({ tp: 0, fp: 0, recall: 0, legitFpr: 0, precision: 1 });
  });

  it("the pass line: legit FPR ≤ 2 % (at least 1 allowed), recall ≥ 80 %, 0 pushes, 0 failed calls", () => {
    const many = [...Array.from({ length: 10 }, (_, i) => c(`s${i}`, "spam")), ...Array.from({ length: 100 }, (_, i) => c(`l${i}`, "legit"))];
    const all = (n: number, pre: string) => Object.fromEntries(Array.from({ length: n }, (_, i) => [`${pre}${i}`, true]));
    expect(meetsPassLine(score(many, { ...all(8, "s"), ...all(2, "l") }), 0)).toBe(true);
    expect(meetsPassLine(score(many, { ...all(8, "s"), ...all(3, "l") }), 0)).toBe(false); // 3 of 100 legit
    expect(meetsPassLine(score(many, all(7, "s")), 0)).toBe(false); // recall 70 %
    expect(meetsPassLine(score(many, all(10, "s")), 1)).toBe(false); // a failed call
    expect(meetsPassLine(score(many, all(8, "s"), { s9: true }), 0)).toBe(false); // a spam push
    expect(meetsPassLine(score(cases.slice(0, 4), { s1: true, s2: true, s3: true, l1: true }), 0)).toBe(true); // 1 allowed
  });
});

describe("the dev set", () => {
  it("parses: 30 cases, 15 spam and 15 legit, unique ids", () => {
    const cases = parseCases(jsonl);
    expect(cases).toHaveLength(30);
    expect(cases.filter((x) => x.gold === "spam")).toHaveLength(15);
    expect(new Set(cases.map((x) => x.id)).size).toBe(30);
  });
});

describe("the held-out sets", () => {
  it("parse with label as gold: C 60 spam and 60 legit, P 50 and 50", () => {
    const count = (t: string, g: string) => parseCases(t).filter((x) => x.gold === g).length;
    expect([count(heldC, "spam"), count(heldC, "legit"), count(heldP, "spam"), count(heldP, "legit")]).toEqual([60, 60, 50, 50]);
    expect(parseCases(heldP)[0].from).toBeUndefined();
  });
});
