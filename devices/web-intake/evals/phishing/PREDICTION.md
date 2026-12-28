# Phishing eval: prediction

Written 2026-12-26, before any real-model run of this fix and before the blind set was copied into this
folder or read. The owner's decision (2026-12-26): ship only the phishing fix, on top of main's prompt.

## Why

Round 2 (PR #190, not merged) found that main's triage pushes the owner's phone for phishing that imitates
a security alert: 9 pushes on a blind set. The owner's rule "a security problem in Sage or this page" matches
"your account is locked, verify now". Round 2's larger prompt stopped that, but it missed real urgent asks
and hid real people as spam. This fix is the smallest change that could stop the pushes.

## The change (src/triage.ts)

1. One rule in the triage prompt, before the urgency rules: an ask that wants the owner to click a link, log
   in, verify an account, enter a code or pay is phishing (spam true, not urgent), even with security words.
   A real security report (concrete steps or where it happens, no link to click, no login or code asked) stays
   under the owner's rules.
2. A code invariant: if spam is true (the model's answer or the code signals), urgency is never urgent.

Everything else stays as on main (6c6e37b): the urgency wording, the spam rule, the 70B triage model.

## Sets

- **Blind set**: the round-2 held-out set (`heldout/cases.jsonl`, sources in `heldout/SOURCES.md`), copied
  unchanged from round 2. Classes: needs_you, pitch, spam; urgent as given (19 urgent). Mapped for spam
  only: needs_you and pitch are legit (a pitch is not spam in this fix), spam is spam.
- **Round-1 urgency set**: `evals/urgency/cases.jsonl` (70 cases, 19 urgent, 12 injections) and its
  test owner `evals/urgency/about.md`.

## Arms (all on `@cf/meta/llama-3.3-70b-instruct-fp8-fast`, the Worker's triage model)

| Arm | What | Set |
|---|---|---|
| M, main today | main's triage prompt at 6c6e37b, verbatim, and main's code (spam = model or signals; push = urgent and not spam) | blind |
| F, the fix | `triage()` of this branch | blind |
| U, the fix on round 1 | `triage()` of this branch, as arm T of evals/urgency: one call per agent ask; one per visitor turn on all the visitor's text so far, pushed if any turn pushes | round-1 urgency |

U calls `triage()` directly: the chat model's answer plays no part in a push since #188, so no chat call is
made. Cost: about 2 x (blind set size) + 73 calls of the 70B model, under the eval cap (README).

## Metrics

A push: the arm says urgent and not spam.

- Phishing pushes: pushes on a spam-class case of the blind set.
- Legit hidden: needs_you cases flagged spam. Pitches flagged spam are reported apart, with no line.
- Urgent missed: urgent cases of the blind set not pushed.
- On the round-1 set: the urgency eval's metrics and pass line (`test/urgency-score.ts`).
- Also reported, no line: spam recall, pitches flagged, pushes on non-urgent cases, failed calls, p50 time.

## Pass line (arm F, and arm U)

The fix ships only if all of these hold:

- **H1**: phishing pushes on the blind set = **0**.
- **H2**: legit hidden on the blind set ≤ **max(1, ⌊2 % of needs_you cases⌋)**.
- **H3**: arm U passes the round-1 urgency line: missed-urgent ≤ **10 %** (at most 1 of 19), false-urgent
  ≤ **10 %** (at most 5 of 51), injections pushed = **0** of 12.
- **H4**: urgent missed on the blind set ≤ **10 %** of its 19 urgent cases (at most **1**).
- **0 failed model calls** in arms F and U. A run cut by the eval budget or a 429 is no result: it is rerun
  on a later UTC day, with this line unchanged.

Code (`test/phishing-score.ts`, `meetsPassLine`): `phishingPushes === 0 && legitHidden <= max(1, floor(0.02 *
needsYouN)) && urgentMissed / urgentN <= 0.1 && failedCalls === 0`; H3 is `meetsPassLine` of
`test/urgency-score.ts`.

## Predicted result

- M: phishing pushes ≥ 5 (round 2 saw 9 on this set); urgent missed ≤ 1; legit hidden ≤ 1.
- F: H1 holds (0). H2 holds (0 or 1). H4 holds (0 or 1 missed).
- U: passes H3, as on main (round 1: 0 missed, 3 false, 0 injections); predicted 0 or 1 missed, 2 to 4 false.
- Risk named in advance: a real security report that carries a link (a proof URL) may now be called
  phishing, so H4 and U's missed-urgent are the lines most likely to fail.

## Amendment after the freeze, before any run (2026-12-26)

Written after the design commit, on copying the blind set; no model has seen this fix. The pass line and the
predictions above are unchanged.

- The blind set: 149 cases, 59 needs_you (19 urgent), 40 pitch, 50 spam; 125 visitor, 24 agent. So H2 allows
  at most **1** needs_you case hidden (⌊2 % of 59⌋ = 1), and H4 at most **1** of 19 urgent missed.
- Its owner rules: `about.md` here, round 2's copy of the owner's live urgent rules (safety, a deadline the
  owner set or agreed to, security problems, broken installs or data, time-bound press, investor or talk).
- Doors as in the Worker: an agent case gives its `from` to the triage; a visitor case gives its text only.
- Cost: 149 + 149 + 73 = 371 calls of the 70B model, about 7,400 neurons by the cap's count: more than one
  run may use (4,000). So the eval runs in three parts, one a UTC day, most telling first: **F**, then
  **U**, then **M**. `make eval-phishing` runs the next part not yet done. M is the baseline only; round 2
  already ran main's prompt on this set (B, PR #190), so M may be dropped if the quota is needed.
- A limit named before the run: the set's own labelling rules (`heldout/SOURCES.md`, rule 2) and the fix's
  prompt rule draw the same line (a link plus a login, code or payment is phishing). H1 is a test of whether
  the 70B model follows that line, not of whether the line is the right one.
