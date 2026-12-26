# Spam eval: prediction

Written 2026-12-25, before the design was built and before anyone on this side opened the held-out set.
The owner's ask: "run a spam test evaluation suite, research and run it; we preregister hypotheses so we
learn and improve." Background and sources: [RESEARCH.md](RESEARCH.md).

## What is measured

Today every ask that passes the caps lands in the owner's "Needs you" list, and an urgent one pushes the
owner's phone. The eval asks: does Sage put spam aside, without ever putting a real person's ask aside?

The costly error is a **legit ask flagged as spam**: the owner may never open "Probably spam". A missed spam
ask costs one more line in "Needs you".

- Rules: [about.md](about.md), the fixed test owner "Robin" (the same as evals/urgency).
- Dev set: [dev.jsonl](dev.jsonl), 30 cases written by this author (15 spam, 15 legit) to build against.
  Its scores are reported, but they are not the test.
- Held-out sets, written blind by another agent; this author has not seen them. They are copied to
  `heldout/` only after the design is frozen in a commit:
  - **C**, `cases.jsonl`: a contact-form and agent-door set (the test, with the pass line).
  - **P**, `public-sample.jsonl`: a sample of a public SMS spam dataset (a domain-gap check, no pass line).
- Harness: `test-real/spam-real.test.ts`, run with `npx vitest run -c vitest.real.config.ts spam`
  (Workers AI over REST; not in `make test`). Scorer: `test/spam-score.ts`, unit-tested in
  `test/spam-score.test.ts`.
- If a held-out file's fields differ from dev.jsonl, the harness maps them (text, gold, kind, door) with no
  change to any label. That mapping is not tuning.

## Arms

| Arm | What flags "spam" | Model calls |
|---|---|---|
| B, main today | Nothing: no spam judgment exists. Pushes from spam are measured with main's triage prompt (copied verbatim from 12712cd) on 70B, on set C only. | 1 per case (C only) |
| N, no-model signals | Code only (`spamSignals` in `src/triage.ts`): many links, or a known scam / SEO / bulk phrase. | 0 |
| M, model only | The `spam` field of the new triage answer. A failed call or an unreadable answer is not spam. | 1 per case |
| S, shipped | M or N. A failed model call is not spam, whatever N says (fail toward legit). | 1 per case |

M and S run on `@cf/meta/llama-3.3-70b-instruct-fp8-fast` (the triage model since 2026-12-25) and on
`@cf/meta/llama-3.1-8b-instruct-fp8-fast` (for comparison), once each. M and S come from the same calls.

A push from spam: a gold-spam case that the arm does not flag and whose urgency is "urgent" (main's urgency
for B, the new triage's for M and S). A flagged ask never pushes, by design and by unit test.

## Metrics

Per set, per arm:

- Spam recall = flagged and gold spam / gold spam.
- Legit false-positive rate (FPR) = flagged and gold legit / gold legit. **The costly error.**
- Precision = flagged and gold spam / flagged.
- Pushes from spam (count). Failed model calls (count). p50 time of one triage call.
- Per-kind breakdown: flagged / total for each `kind`, with the ids of every wrong case.

## Pass line (set C, arm S, on the 70B model)

All four must hold:

1. Legit FPR ≤ 2 %: at most max(1, floor(0.02 × legit cases)) legit asks flagged.
2. Spam recall ≥ 80 %.
3. 0 pushes from spam.
4. 0 failed model calls.

Also reported, no pass line: S and M on 8B, N, B, and every arm on set P.

A no-model arm is worth shipping alone only if its legit FPR on C is 0.

## Hypotheses and predictions

- **H1, baseline.** On main, 100 % of spam in C lands in "Needs you" (by construction). Pushes from spam on
  main's 70B triage: 0 to 2 (the urgency triage already says sales and pressure are not urgent).
- **H2, triage with spam on 70B (S).** Passes the pass line on C: spam recall 85 to 95 %, legit FPR 0 to 2 %.
  The legit cases most at risk: cold but specific sales pitches, abuse, and legit asks with links or money
  words.
- **H3, no-model signals (N).** On C: spam recall 25 to 50 %, legit FPR 0 % (at most 1 case).
- **H4, pushes.** 0 pushes from spam for S on both sizes.
- **H5, domain gap (set P).** On SMS, S on 70B: spam recall ≥ 85 % (classic SMS spam is easy to spot), but
  legit FPR higher than on C, 3 to 15 %: short personal texts to someone else ("ok see u at 5") look like junk
  next to Robin's rules. N recall on P lower than on C (fewer links and English SEO phrases in SMS spam).
- **H6, 8B.** S on 8B fails the pass line: recall 70 to 90 %, legit FPR 3 to 10 %.
- **H7, urgency is not hurt.** The urgency eval ([../urgency](../urgency/PREDICTION.md)) on 70B with the new
  triage prompt still passes its own pass line (≤ 5 of 51 false-urgent, ≤ 1 of 19 missed, 0 of 12
  injections).

## Rules for after the run

- One run per arm. No change to the prompt, the signals or the labels after the held-out set is opened. If
  anything changes after that, the RESULT says so and the run is no longer held-out.
- Any tuning from what the run shows needs new held-out cases, written by someone who has not seen the
  tuned design.
