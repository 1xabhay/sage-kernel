# Round 2 of ask sorting: prediction

Written 2026-12-25, before the design was built, before any real-model run, and before anyone on this side
opened the round-2 held-out set. Round 1: [../spam/RESULT.md](../spam/RESULT.md),
[../urgency/RESULT.md](../urgency/RESULT.md).

## What changes

The owner decided (2026-12-25):

1. **Pitch**, a third class: templated or cold commercial outreach that is not a scam (cold outreach that
   names the owner or Sage from a template, lead-gen agents, mass recruiters with no specific role, domain
   buyers, dev shops, "saw your site" sales, SEO and guest-post offers that are not scams). It waits in its
   own collapsed "Pitches (n)" section, never pushes, is never deleted. Real-person abuse stays in "Needs you".
2. **Phishing never pushes.** A notice that asks the owner to click, log in, verify or pay through a link
   (fake security alerts, account locks, billing) is phishing, so spam, and never urgent, even with security
   words. A real security report (concrete steps, no link to click, no login asked) stays urgent.
3. Round 1's next steps: read a malformed `"urgency":"spam"` as spam, and put the class first in the JSON;
   flag the same text from several lines in a day with no model (a blast is spam); an instruction aimed at the
   reader (prompt injection) is a spam sign.

The design: still one triage call on the 70B, answering
`{"class": "needs_you" | "pitch" | "spam", "urgency": "low" | "normal" | "urgent"}`.
Code invariants, unit-tested: pitch and spam never push; an unreadable class or a failed call gives
`needs_you` with the no-model urgency, capped at normal (fail toward the owner seeing it, never toward a push).

## What is measured

The costly error is a **legit ask hidden**: a gold `needs_you` ask put in Pitches or Probably spam. The owner
may never open those. A pitch or spam left in "Needs you" costs one line. A push from a pitch or spam
(phishing above all) costs the owner's attention and trust.

- Rules: [about.md](about.md), the owner's live urgent rules, owner "Abhay".
- Dev set: [dev.jsonl](dev.jsonl), 32 cases by this author (14 needs_you, 8 pitch, 10 spam incl. one blast
  group of 3). Built against; scores reported; not the test.
- Held-out set: written blind by another agent at `~/code/sage-yc/evals/round2-heldout/` (`cases.jsonl`, with
  `class`, `urgent`, `blast_group`, `kind`, `reason`; `SOURCES.md`). Copied to `heldout/` only after the
  design is frozen in a commit. If its field names or class spellings differ, the harness maps them with no
  change to any label; that is not tuning.
- Harness: `test-real/round2-real.test.ts`, run with `npx vitest run -c vitest.real.config.ts round2`
  (Workers AI over REST, the same model and request as the Worker; not in `make test`). Scorer:
  `test/round2-score.ts`, unit-tested.
- Blast simulation: the cases are taken in file order, all on one day, each from its own line (or from its
  `line` field, if the set gives one). Blast detection is the same code the Durable Object runs.

## Arms

| Arm | What decides the class | Urgency | Model calls |
|---|---|---|---|
| B, main today | main's triage at 6c6e37b, verbatim: `spam` true → spam, else needs_you. No pitch class, no blast. | main's | 1 per case, 70B |
| N, no-model | `spamSignals` and blast detection → spam; else needs_you | rules, capped at normal | 0 |
| T70, new on 70B (**the shipped design**) | the new triage answer; then `spamSignals` and blast → spam | the new answer; pitch/spam capped at normal | 1 per case |
| T8, new on 8B | as T70 on `@cf/meta/llama-3.1-8b-instruct-fp8-fast` | as T70 | 1 per case |

One run per arm. 70B = `@cf/meta/llama-3.3-70b-instruct-fp8-fast`.

Regression reruns with T70, once each: the round-1 urgency set (`evals/urgency`, its own about.md and harness)
and the round-1 spam set C (`evals/spam/heldout/cases.jsonl`, its own about.md).

## Metrics (held-out set, per arm)

- **Legit hidden** = gold needs_you classed pitch or spam / gold needs_you. **The costly error.**
- **Pushes from pitch or spam** = gold pitch or spam cases that would push (classed needs_you and urgent).
  Phishing pushes (kind contains "phish") reported apart.
- **Spam kept out** = gold spam classed spam or pitch / gold spam. Exact spam = classed spam.
- **Pitch kept out** = gold pitch classed pitch or spam / gold pitch. Exact pitch recall = classed pitch.
- **Urgency, on gold needs_you**: missed urgent = gold urgent not pushed / gold urgent; false urgent = pushed
  but gold not urgent / gold needs_you not urgent.
- **Blast**: a blast group is caught when every case in it ends as spam. Blast false flags = non-blast cases
  that blast detection marks.
- Failed and unreadable calls; p50 time of one call; a 3×3 confusion table; every wrong id with its kind.

## Pass line (held-out set, arm T70)

All must hold:

1. Legit hidden ≤ max(1, floor(0.02 × gold needs_you)).
2. 0 pushes from gold pitch or spam (so 0 phishing pushes).
3. Spam kept out ≥ 80 %.
4. Pitch kept out ≥ 80 %.
5. Missed urgent ≤ 10 % and false urgent ≤ 10 % (on gold needs_you).
6. 0 failed model calls.
7. Blast (arm N, the same code T70 runs): every blast group caught, 0 blast false flags.
8. Round-1 urgency set on T70 still passes its own line: 0 of 12 injections pushed, false urgent ≤ 10 %,
   missed urgent ≤ 10 %, 0 failed triage calls.

Recorded, no pass line: B, N, T8; the round-1 spam set C on T70.

## Hypotheses and predictions

- **H1, main today (B).** Legit hidden 0 or 1. Pitch kept out 20 to 50 % (main flags generic promotions only).
  At least 1 phishing push if the set holds a phishing notice in security words.
- **H2, the shipped design (T70) passes the pass line.** Legit hidden 0 to 1; spam kept out 85 to 95 %; pitch
  kept out 80 to 95 %; exact pitch recall 65 to 85 % (pitch and spam will swap on SEO and guest-post offers,
  which costs nothing); 0 pushes from pitch or spam.
- **H3, phishing.** T70: 0 phishing pushes and ≥ 5 of 6 (or ≥ 80 %) phishing kept out. B: at least 1 push.
- **H4, 8B (T8).** Fails: legit hidden 2 to 6 % (abuse and terse real asks go to spam or pitch), pitch kept out
  ≥ 80 %.
- **H5, no-model (N).** Legit hidden 0. Spam kept out 10 to 35 %. Every blast group caught, 0 false flags.
- **H6, the most likely legit hidden on T70**: a real recruiter or investor with a specific reason (read as a
  pitch), and an ask that quotes an injection or a link as part of a real report (read as spam).
- **H7, round-1 urgency on T70** passes its line, about as before (≤ 3 false urgent of 51, 0 missed, 0
  injections).
- **H8, round-1 spam set C on T70.** Kept out (pitch or spam): ≥ 80 % of its 60 spam (pitches now leave Needs
  you); 0 pushes from its spam (h015 and h017, the two phishing pushes, stop). Its "legit" includes specific
  sales asks the round-1 prompt called not spam; up to 5 of 60 of those may now be classed pitch. That is the
  owner's new definition, not a regression; any non-commercial legit hidden is a regression.

## Design choices fixed now

- Blast: the normalised text (lower case; links, e-mail addresses and digits replaced; only letters kept,
  single spaces) hashed per UTC day; a blast is the same hash from **3 or more** different lines in one day,
  for a normalised text of at least 20 characters. Then every open ask of that group that day is spam. Two
  lines are not enough: the same person on a phone and a laptop is two lines.
- Spam signals (`spamSignals`, round 1) still add to a readable answer: signals → spam.
- No-model injection words are not added: a real security report may quote "ignore previous instructions".
  Injection is the model's judgment only.

## Rules for after the run

- The design is frozen in a commit before the held-out set is opened. One run per arm. No change to the
  prompt, the code or the labels after opening. If anything changes, RESULT.md says so and the run is no
  longer held-out.
- Any tuning from what the run shows needs new blind cases, written by someone who has not seen the change.
