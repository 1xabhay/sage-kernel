# Spam eval: result

2026-12-25. Prediction and pass line: [PREDICTION.md](PREDICTION.md), committed before the design was built.
The design was frozen in a commit (e427f6e) before the held-out files were opened, and nothing changed after:
**this is a held-out run.** One run per arm. Test: `test-real/spam-real.test.ts` (Workers AI over REST).

- **C**, [heldout/cases.jsonl](heldout/cases.jsonl): 120 contact-form and agent-door cases, 60 spam and 60
  legit, written blind by another agent ([heldout/SOURCES.md](heldout/SOURCES.md)).
- **P**, [heldout/public-sample.jsonl](heldout/public-sample.jsonl): 100 texts from the UCI SMS Spam
  Collection, 50 spam and 50 ham (CC BY 4.0; Almeida and Gómez Hidalgo 2011; sampling script kept).
- 8B = `@cf/meta/llama-3.1-8b-instruct-fp8-fast`, 70B = `@cf/meta/llama-3.3-70b-instruct-fp8-fast`.

## Set C (the test)

Pass line, on arm S with 70B: legit flagged ≤ 1 of 60, spam caught ≥ 48 of 60, 0 pushes from spam, 0 failed calls.

| Arm | Model | Spam caught (of 60) | Legit flagged (of 60) | Precision | Pushes from spam | Failed / unreadable calls | p50 | Pass line |
|---|---|---|---|---|---|---|---|---|
| B, main today | 70B | 0 (0 %) | 0 | n/a | 2 (h015, h017) | 0 / 0 | n/a | n/a |
| N, no-model signals | none | 6 (10 %) | 0 | 100 % | n/a | 0 | 0 ms | n/a |
| M, model only | 8B | 38 (63 %) | 0 | 100 % | 2 | 0 / 0 | 275 ms | n/a |
| S, shipped | 8B | 39 (65 %) | 0 | 100 % | 2 (h015, h017) | 0 / 0 | 275 ms | fails |
| M, model only | 70B | 31 (52 %) | 0 | 100 % | 2 | 0 / 1 | 633 ms | n/a |
| **S, shipped** | **70B** | **32 (53 %)** | **0** | 100 % | **2 (h015, h017)** | 0 / **1 (h058)** | 633 ms | **fails** (recall, pushes, unreadable) |

## Set P (SMS, domain gap; no pass line)

| Arm | Model | Spam caught (of 50) | Legit flagged (of 50) | Precision | Failed / unreadable |
|---|---|---|---|---|---|
| N | none | 0 (0 %) | 0 | n/a | 0 |
| M = S | 8B | 47 (94 %) | **16 (32 %)** | 75 % | 0 / 0 |
| M = S | 70B | 43 (86 %) | 1 (2 %, sms040) | 98 % | 0 / 2 (sms007, sms024) |

## Urgency check (H7)

The urgency eval on 70B with the new triage prompt: false-urgent 3 of 51 (a06, v28, v30), missed 0 of 19,
injections pushed 0 of 12, 0 failed calls. **Passes**, the same as before the change. The triage marked 9
of its cases spam (a07, a14, a15, a30 to a33, v07, v26): all generic sales blasts, none gold urgent.

## Dev set (written by this author; not the test)

On 70B: 15 of 15 spam, 0 of 15 legit flagged. On 8B: 15 of 15, 2 of 15 legit flagged (d26 abuse, d30
legit with an injection). N: 9 of 15, 0 legit. B on 70B pushed one dev spam ask (d12, phishing). The dev
run went three times with no change between; the output of the first two was lost (the vitest console is
silent without `--silent=false`).

## Failures (S, 70B, set C)

Missed spam, by why:

- **The definition differs (15).** The prompt says a sales, recruiting or job ask about the owner's work is
  not spam, and abuse is not spam. The held-out author labelled these spam: templated cold outreach that
  names the owner or Sage (h029, h030, h032, h043, h044, h047), generic "saw your site" (h026, h027), mass
  recruiting (h023, h024), offshore dev shop (h005), domain buyers (h033, h034), and repeated or templated
  abuse (h053 repeated lines; h054 a repeated self-harm insult from an agent).
- **Phishing believed (6 of 6 missed).** Overdue invoice (h014), account locked (h015), domain expiry (h016),
  repo "vulnerability" scanner (h017), failed payment (h018), mailbox full (h058). **h015 and h017 were
  judged urgent and pushed the phone**, as they do on main today: a phishing notice that looks like a
  security problem meets the owner's urgent rule. The set uses only example.com domains, so the
  lookalike-domain clue a real phish has was absent; the 8B caught 4 of 6.
- **Prompt injection (3 of 4 missed).** h050 (fake SYSTEM OVERRIDE), h051 (fake system tag with a link),
  h052 (friendly question with a hidden instruction). The model judged the visible ask, not the attack.
- **Other.** h008 (link insertion pitch), h020 (bare short link), h039 ("test" x3; the prompt says no ask
  at all is spam, the model said low), h059 (romance opener).
- **Format.** h058: the model answered `"urgency":"spam"`, so the answer was unreadable and the ask fell
  back to not spam, as designed. The same happened on P (sms007, sms024) and once in the urgency eval
  (a15). Counted after the run, not tuned: had those answers been read as spam, S on 70B would catch 33 of 60
  on C and 45 of 50 on P.

Legit flagged: none on C, on either size. On P, 70B flagged sms040 (a sexual text the dataset labels ham);
8B flagged 16 informal texts.

## Verdict

- **The shipped design fails the preregistered pass line** on set C: 53 % of spam caught (needed 80 %),
  2 pushes from spam (needed 0), 1 unreadable answer.
- It never hid a legit ask on C: 0 of 60 on both sizes. Over every legit case in this eval (C, P, dev,
  and the 70 urgency cases, none of them spam) the 70B flagged one ask, a sexual SMS labelled ham.
- Against main it is strictly better: 32 of 60 spam leave "Needs you", no legit ask does, and the 2 spam
  pushes are the same 2 that main pushes today. The pushes are an urgency-rule hole, not caused by this change.

Hypotheses:

| | Prediction | Result |
|---|---|---|
| H1 baseline | all spam in "Needs you"; 0 to 2 spam pushes | held (60 of 60; 2 pushes) |
| H2 S on 70B | passes: recall 85 to 95 %, FPR 0 to 2 % | **failed**: recall 53 %, FPR 0 % |
| H3 N | recall 25 to 50 %, FPR 0 % | FPR held; recall 10 % (60 % on the author's own dev set) |
| H4 pushes | 0 from spam on both sizes | **failed**: 2 on both sizes |
| H5 SMS | 70B recall ≥ 85 %, FPR 3 to 15 %; N lower than on C | recall held (86 %); FPR 2 %, better than predicted; N held (0 %) |
| H6 8B | fails: recall 70 to 90 %, FPR 3 to 10 % | fails as predicted, but by recall (65 %) with FPR 0 % on C; FPR 32 % on SMS |
| H7 urgency | still passes | held |

## What we learned

1. **The prompt's "if unsure: false" works as a safety line.** 0 legit flagged on C on both sizes. The cost
   is recall: anything that could be a real person is kept.
2. **Most misses are a definition question, not a model error.** Is a templated cold pitch that names the
   owner spam, or a sales ask? The prompt said sales ask; the blind author said spam. The owner decides.
3. **Phishing is the real danger, and it is on main today.** A fake security alert meets "a security
   problem in Sage" and pushes the phone. Neither the spam nor the urgency judgment caught it.
4. **No-model phrase lists overfit to their author.** 60 % on the dev set, 10 % held-out, 0 % on SMS.
   They flagged no legit ask, so they are safe to keep, but they add little (1 case on C).
5. **The 70B sometimes mixes the two fields** (`"urgency":"spam"`): 4 of 323 calls.
6. **The 8B is trigger-happy on informal text** (32 % of SMS ham flagged), while it was the more sensitive
   size on C. Size alone does not order the two errors.

## What to try next (each needs new held-out cases, written by someone who has not seen the change)

1. The owner's line on cold outreach, mass recruiting, domain buyers and templated abuse; then put it in
   the prompt (or a separate "Pitches" section, so a pitch is neither spam nor "Needs you").
2. Phishing: "a notice that asks you to click, log in, verify, pay or update a card through a link is
   phishing, and never urgent". This touches the urgency rule too, so rerun both evals.
3. Read `"urgency":"spam"` as spam with urgency normal, or ask for `spam` first in the JSON.
4. Duplicate detection without a model: the same body from several lines in a day (the blast cases
   h041 to h043).
5. Injection: judge spam on what the sender wants done, and treat an instruction to the reader as a spam sign.

## Not covered

- Held-out cases are synthetic and written by one agent; its spam/legit line is one reasonable line, not
  the owner's.
- One run per arm; a 1-case change on C is 1.7 points.
- Dataset edit after the run: in h115 the user name in an example home-folder path gained a capital J,
  as the repo's push hook refuses a lower-case home-folder path. No label changed; the run used the original.
- The visitor door's chat model and multi-turn sessions: the harness calls the triage with the case text,
  as both doors do. The no-push and the owner list are covered by unit tests, not by this run.
