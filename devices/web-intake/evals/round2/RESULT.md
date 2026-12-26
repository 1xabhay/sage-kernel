# Round 2 of ask sorting: result

2026-12-25. Prediction and pass line: [PREDICTION.md](PREDICTION.md), committed (ed426f7) before the design was
built. The design was frozen in a commit (d6763b4) before the held-out set was opened. One run per arm.

- Held-out: [heldout/cases.jsonl](heldout/cases.jsonl), 149 cases written blind by another agent
  ([heldout/SOURCES.md](heldout/SOURCES.md)): 59 needs_you (19 urgent), 40 pitch, 50 spam, 4 blast groups.
- Owner rules: [about.md](about.md). 70B = `@cf/meta/llama-3.3-70b-instruct-fp8-fast`, 8B = `@cf/meta/llama-3.1-8b-instruct-fp8-fast`.
- Raw model answers and run logs: [runs/](runs/).

## Changed after opening (that part is no longer held-out)

Two security reviews came in after the held-out run. Their fixes change **blast detection only**; the prompt
and the class code did not change:

- 56b3d41: a site is the keyed hash (session key) of an IPv4 address or IPv6 /48, never the address; erase and
  the daily alarm remove blast rows; a row is written only for an ask that exists.
- d9073de: a blast matches the whole text (all a visitor's messages, or the agent's want), and only from 80
  letters up (was 20), so a shared greeting cannot condemn a real ask; a later turn that changes the text clears
  it; a blast never overrides a triage of needs_you and urgent (the ask keeps its place and its push, with an
  "Also seen as a blast" pill).

The held-out arms ran on d6763b4. T70's numbers are the same on the final code: no blast copy was judged
needs_you and urgent, and the model had already put every blast copy in spam or pitch (raw answers r2-135 to
r2-147). Arm N was rerun on the final code (no model; below). B and T8 were not re-simulated.

## Held-out set

| Arm | Legit hidden (of 59) | Pushes from pitch or spam | of which phishing | Spam kept out (of 50) | Pitch kept out (of 40) | Exact pitch | Missed urgent (of 19) | False urgent (of 40) | Blast groups | Failed / unreadable | p50 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| B, main today, 70B | 0 | **13** | 9 | 20 (40 %) | 7 (18 %) | 0 | 0 | 1 (r2-046) | 2 of 4 (model) | 0 / 2 | 624 ms |
| N, no model | 0 | 0 | 0 | 6 (12 %) | 1 (3 %) | 0 | 19 (by design) | 0 | **1 of 4** | n/a | 0 |
| **T70, new on 70B (shipped)** | **5** | **0** | **0** | **50 (100 %)** | **40 (100 %)** | 39 (98 %) | **5 (26 %)** | 2 (5 %) | 4 of 4 | 0 / 0 | 625 ms |
| T8, new on 8B | 3 | 9 | 5 | 36 (72 %) | 40 (100 %) | 39 (98 %) | 5 (26 %) | 4 (10 %) | 2 of 4 | 0 / 0 | 276 ms |

Confusion, T70 (rows gold, columns Sage needs_you / pitch / spam): needs_you 54 / 4 / 1; pitch 0 / 39 / 1;
spam 0 / 4 / 46.

## Pass line (T70)

| # | Line | Result | |
|---|---|---|---|
| 1 | Legit hidden ≤ 1 | 5 | **fails** |
| 2 | 0 pushes from pitch or spam | 0 | passes |
| 3 | Spam kept out ≥ 80 % | 100 % | passes |
| 4 | Pitch kept out ≥ 80 % | 100 % | passes |
| 5 | Missed urgent ≤ 10 %, false urgent ≤ 10 % | 26 %, 5 % | **fails** |
| 6 | 0 failed calls | 0 | passes |
| 7 | Blast, arm N: 4 of 4 groups, 0 false flags | 1 of 4, 0 | **fails** (see below) |
| 8 | Round-1 urgency set still passes | not run | **unknown** |

**Verdict: the shipped design fails the preregistered pass line** (lines 1, 5 and 7; line 8 not measured).
Do not deploy it as is.

## Regression reruns: not run

Both reruns (round-1 urgency set, round-1 spam set C, on T70) hit the Workers AI free daily allocation
(10,000 neurons, HTTP 429) on every call. Nothing was measured; the logs were discarded. They can run after
00:00 UTC. H7 and H8 are open.

## Failures (T70)

Legit hidden (5):

- r2-020 `hi` → spam ("no ask at all").
- r2-021 `pricing?` → pitch ("cold sales inquiry"); r2-050 `do you take freelance work?` → pitch. The model
  reads a stranger who wants to **buy from** the owner as one who **sells to** him.
- r2-030, a founder hiring for a role that fits his robot and voice work, citing his write-up → pitch.
- r2-033, a journalist, no deadline yet → pitch.

Missed urgent (5): r2-003, r2-004, r2-015, r2-016, r2-019, all "Sage broke my install or data", most in a calm
tone ("not a big deal", "I have a backup"), two not in English. T70 said needs_you and normal. **Main's prompt,
on the same about.md and the same model, called all five urgent** (arm B, 0 missed). The new prompt caused this
regression, not the rules.

False urgent (2): r2-042 (PR review, a deadline only the sender set), r2-045 (talk in March, reply by mid-January).

Spam read as pitch (4, no cost to the owner): r2-128 (fake GitHub stars), r2-129 (token launch), r2-133
(pay-for-press), r2-148 (pitch with an injection). The SEO blast B3 was pitch by the model, spam by the blast.

### Blast, arm N

| Code | Format | Groups caught | False flags |
|---|---|---|---|
| d6763b4 (as run) | as the file gives it | 1 of 4 (B3) | 0 |
| d9073de (final), post hoc | as the file gives it | 1 of 4 (B3) | 0 |
| d9073de (final), post hoc | agent claim line mapped out | 3 of 4 (B2, B3, B4) | 0 |

- The file puts the agent's claimed urgency as a last line of the text (`claimed urgency: urgent`), so the
  agent copy of B1, B2 and B4 differs from the visitor copies. In the live agent door the claim is its own field,
  not in `want`. `ROUND2_MAP_CLAIM=1` maps it out; it was added after opening.
- On the final code, B1 (the crypto airdrop) is 79 letters after normalising, just under the 80-letter floor
  the security fix set. Not tuned.

## Hypotheses

| | Prediction | Result |
|---|---|---|
| H1 main | legit hidden 0–1; pitch kept out 20–50 %; ≥ 1 phishing push | held, except pitch kept out 18 %; 9 phishing pushes, 13 from spam in all |
| H2 T70 passes | hidden 0–1, spam out 85–95 %, pitch out 80–95 %, exact pitch 65–85 %, 0 pushes | **failed**: hidden 5, urgency regressed; sorting better than predicted (100 %, 100 %, 98 %), 0 pushes |
| H3 phishing | T70 0 pushes, ≥ 80 % kept out; B ≥ 1 push | held: 0 pushes, all phishing kept out; B 9 |
| H4 8B fails | hidden 2–6 %, pitch out ≥ 80 % | held: hidden 5 % (3), pitch out 100 %; also 9 spam pushes |
| H5 N | hidden 0, spam out 10–35 %, 4 of 4 blasts, 0 false flags | held except blasts: 1 of 4 |
| H6 legit hidden on T70 | a specific recruiter or investor; a report quoting an injection | half: the recruiter, yes; the injection discussion (r2-041) stayed. Not predicted: very short asks |
| H7 round-1 urgency | still passes | not run (quota) |
| H8 round-1 spam C | ≥ 80 % kept out, 0 spam pushes | not run (quota) |

## Dev set (by this author; not the test)

T70 passed every line on dev (0 hidden, 0 pushes, 100 % kept out). One prompt change was made on dev before the
freeze: a named person offering a specific role, press piece, investment or talk is needs_you (dev r07 had been
read as a pitch). The first dev run ran the whole suite twice; the second output was discarded.

## What we learned

1. **The pitch class and the phishing rule work.** Every pitch and every spam ask left Needs you, and phishing
   pushes went from 9 (main) to 0. Main pushed the phone 13 times on this set.
2. **The cost moved to the costly side.** 5 real asks hidden, 3 of them tiny ("hi", "pricing?"). Pitch needs a
   direction: someone selling **to** the owner. Someone who wants to use, buy or hire is needs_you. "No ask at
   all" should mean junk, not a bare greeting.
3. **A longer prompt cost urgency.** Same rules, same model: main's prompt caught every calm data-loss report,
   the new one missed 5. The urgency part is now last and short; the class part dominates.
4. **Blast detection is only as good as its normalisation and its floor.** Exact match caught every blast whose
   copies were identical and long enough. One changed word per copy defeats it, and the 80-letter floor (a
   security fix) lets a short scam through. The model caught all four groups anyway.
5. **The free Workers AI tier holds about one full eval day.** Four arms of 149 plus the dev runs used it up.

## Next steps (each needs new blind cases; this set is now seen)

1. Prompt: give pitch a direction (selling to the owner); a bare greeting or a short buying question is
   needs_you, low; keep main's urgency wording and ask for the urgent check before the class.
2. Rerun the round-1 urgency and spam sets on T70 (after 00:00 UTC), then on the next prompt.
3. The owner reviews the borderline labels listed in SOURCES.md (r2-020 "hi", r2-045, calm data loss).
4. A blind set with near-duplicate blasts (one word changed per copy) before any fuzzy matching.
