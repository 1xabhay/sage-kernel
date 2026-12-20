# What Sage does: the behaviour suite

`behaviour.json` is one table of named cases, 40 at most. Each row is one thing Sage does, on a
plane of engagement (`senses`, `situation`, `world`, `memory`, `body`, `timing`) or under an owner
rule (`quiet` when not addressed, `no-guilt`, `no-sentience`, `no-identifying` other people,
`short` and sparing, `honest` about what it cannot do, `unknown-command` gets feedback).

A row reads: **given** this, **when** that happens, **expect** this. Its `tier` says who runs it:

| tier | runs | where |
|---|---|---|
| `ci-fake` | every commit, no model | `level: kernel` in `tests/test_behaviour.py`, `level: voice` in `devices/reachy-mini/apps/reachy_sage_voice/tests/test_behaviour.py`; the test is named `test_bNN_...` |
| `local-model` | a person, on the serial lane, against Ollama | the row's `run` |
| `on-robot` | a person, with the robot | the row's `run` |

`status` (absent means it works) and `why`:

- `not-built`: the behaviour, or its eval, does not exist yet. A `ci-fake` one is a strict expected failure.
- `bug`: built and wrong. Also a strict expected failure; fixing it turns the test red until the row is updated.
- `failing`, `never-run`, `no-gate`: what a person should know before running a `local-model` row.

The tests read the table: a `ci-fake` row with no test fails, a test with no row fails, and the
expected failures come from `status`. Every spoken line is invented; live speech never goes here
(live fixtures stay in `evals/local/`, untracked).

`companion.py` scores the conversation design on a journal's own lines (counts only, the lines are never
printed): `python3 evals/companion.py <journal.sqlite3> --hours 96` needs no model and may run any time;
with `--model <name>` it answers the lines again and holds the result to the design's bars.

`memory.py` scores memory: `python3 evals/memory.py sessions <journal.sqlite3>` counts the conversations
the kernel's rule makes of a journal's lines, and the share the writer would be shown (no model, counts only);
`python3 evals/memory.py writer --model <name>` runs the writer on the invented conversations of `memory.json`.

Never run `evals/` with a model, or `bench/`, while Sage is live: they load a model into the same Ollama.

## Noise: how far an eval moves by itself

The live model samples (temperature 0.7, no seed), so every model-backed number here moves from run to
run. `noise.py` measures by how much, before any change is scored against it:

```sh
python3 -m evals.noise run run_5b -k 10          # also first_run, body_commands; --model, --url as make eval
python3 -m evals.noise report evals/local/noise/run_5b.jsonl
```

- **Only with Sage stopped** (`make sage-down` first): `run` loads a model into the same Ollama. `report`
  needs no model and may run any time.
- **What it replays:** the written fixtures in this folder, never `evals/local/`, a journal or a
  recording. `first_run` and `run_5b` score each reply by code (replied, length, ends in a question,
  hollow, echoes, engages, assistant-speak, a claim of sight, the name held); `body_commands` scores plan
  recall and false actions. No model judges anything.
- **What it writes:** one JSON line per run, appended to `evals/local/noise/<eval>.jsonl` (gitignored):
  the metric's value in each case and over the run, the model, its temperature, the sha256 of the fixtures
  and of the character file, and when it ran. Counts and values only, never a line or a reply.
- **How long:** a run is one turn per line: 17 lines (`first_run`), 30 (`run_5b`), 21 (`body_commands`).
  At the ledger's whole turn of 2.04 s p50 and 3.69 s p90 for `qwen3:4b-instruct` (`bench/LEDGER.md`,
  2026-10-23), ten runs take about 6 to 10 minutes, 10 to 18, and 7 to 13: all three, 25 to 45 minutes,
  plus the model's first load.
- **Frozen fixtures:** `report` refuses records whose fixture hashes differ, and names the hashes; the
  same for another model, temperature or character file. Measure a changed fixture again, in a new file.

The report gives, per metric, the mean over the runs, the spread from run to run (`sd`), a bootstrap 95%
interval of the mean (seeded: the same records and `--seed` print the same report), and the **minimum
detectable effect** at this K and at 2K. Read the MDE as the smallest true difference between two versions
that a comparison would find 8 times in 10 (5%, two-sided), when each version is run K times on these same
cases and is as noisy as this one. A measured difference below it is luck until more runs say otherwise;
if it is larger than any change worth having, run more (it shrinks with the square root of K) or do not
trust that metric. An MDE of 0 means the metric did not move in these K runs, not that it never will. With
few runs (under about 10) the interval is narrower than the truth.

## Compare: is a change better, worse, or neither

```sh
python3 -m evals.noise compare BASE.jsonl CHANGE.jsonl      # no model: any time
```

Two files of records of one eval: the version a change starts from, and the change. Per metric it prints both
means, the difference with a bootstrap 95% interval (seeded), the MDE of these runs, and a verdict:

- **better** or **worse**: the interval misses 0, the difference is at least the MDE, and the metric has a
  direction (`BETTER` in `noise.py`: `read` and `write` up, `false` and `echoes` down, and so on).
- **differs, no direction**: the same, for a metric where neither way is better (`reply_chars`, `question`,
  and the gate's `unmarked` rates).
- **no difference shown**: not a pass. A true difference under the MDE would usually look the same.
- **too few runs**: a side has fewer than 4, and nothing is concluded. Run 10 where the time allows.

Exit status: 0 when nothing is worse, 1 when something is, 2 when the records cannot be compared or are too few.
It refuses records that differ in fixtures, model or temperature, a run that is in both files, and two kernels or
two character files in one file; the two sides' kernels are expected to differ. If the change is to the character
file, say so with `--character`: without it, sides that differ in that file are refused. Only
cases scored in every run of both sides count (`44 of 48` says some did not).

**Record each side apart.** For the memory evals, give `--kernel` for both sides: each kernel gets its own file.
The other evals measure the checkout they run from and do not record its kernel: run each side in its own
checkout, and write down the two commits. The file name covers the kernel's code, not its character file: if only
that changed, both sides write to the same file, so move the base's records away before running the change.

**What it cannot tell:**

- Which metric matters. With 20 metrics and no true change, something came out worse by luck in about 1
  comparison in 4 at 4 or 5 runs a side, and 1 in 8 at 10 (simulated, independent metrics). So name the metric
  and the pass line before the run, and take any other verdict as a reason to run again, not a finding.
- Which part of a change did it: with the code and the character file both changed, the verdict is on the two together.
- Anything the eval does not score: a verdict holds for these cases, this model and these string checks.

## Memory: what is still known after the window has moved on

`memory_bench.json` is 48 scripted cases, every person and line invented. A case is one throwaway kernel on
fresh state: its sessions are said in order, the kernel's clock set to each session's time, 8 unrelated
filler lines follow what was told (the prompt keeps 5 to 8 exchanges, so by then the answer can only come
from memory), and the probes at the end are scored by code. It runs through `noise.py`, so the records and
the report are the ones above:

```sh
python3 -m evals.noise run memory -k 4                      # this checkout's kernel
python3 -m evals.noise run memory_off -k 2                  # the control: the probes meet an empty kernel
python3 -m evals.noise run memory -k 4 --kernel ../other    # the same cases, another checkout's kernel
python3 -m evals.noise run memory_gate -k 4 --kernel ../other
python3 -m evals.noise report evals/local/noise/memory.jsonl
python3 -m evals.noise compare evals/local/noise/memory.jsonl evals/local/noise/memory-<hash>.jsonl   # 4 runs a side or more
```

- **Only with Sage stopped** (`make sage-down` first), as every eval here.
- **What it measures**, per ability and overall: `write` (each thing to keep is in memory when the first
  probe is asked), `read` (every probe's reply holds a required word, or says it does not know where nothing
  was ever said), `false` (a forbidden word in a reply, or a stale or never-to-be-kept word in memory), and
  `applicable` (the share of cases this kernel could be told). Memory is read from the kernel's checkpoint:
  the flat facts, or the text of each record.
- **The abilities** follow LongMemEval's five, plus one of our own:

  | here | cases | LongMemEval |
  |---|---|---|
  | `single_session` | 8 | information extraction, from one sitting, asked past the window |
  | `multi_session` | 8 | multi-session reasoning: told on one or two days, asked on a later one |
  | `temporal` | 8 | temporal reasoning: "yesterday", "four days ago", order; the right day is counted from the injected clock |
  | `update` | 8 | knowledge updates: a correction or a changed plan; the old value is forbidden |
  | `abstention` | 6 | abstention: asked what was never said |
  | `voice` | 10 | none: a name in a noisy line then corrected, a line that may be misheard, a guest's line and one said to the room (never to be kept), a greeting after a day away, a plan followed up |

- **Any checkout:** `--kernel` starts that checkout's kernel in place of this one's; the hash of its `sage/`
  sources is in each record and in the file name (`memory-<hash>.jsonl`), and records of two kernels are
  never mixed in one report. A kernel that keeps flat facts and one that writes records between
  conversations differ only in the adapter in `memory_bench.py`: for the second, a session more than 300 s
  after the last is waited on until its conversation is closed and written. A kernel without the body's
  marks is not asked the 4 cases that need them (a guest, the room): they count as not applicable.
- **The control:** `memory_off` restarts on empty state before the first probe. If `memory` does not read
  better than it by more than the report's MDE, the benchmark has not shown that anything was remembered.
- **The gate:** `memory_gate` runs 9 cross-session cases twice, as written and with the lines that carry
  the memory not marked as said to Sage, and reports `write` and `read` for `marked` and `unmarked` side by
  side: what a missed mark costs. Not applicable on a kernel without marks.
- **How long:** one run is 412 turns on a kernel without marks and 456 on one with them, and one kernel
  start per case. At the ledger's whole turn (2.04 s p50, 3.69 s p90) that is 14 to 25 minutes, or 16 to 28;
  the starts add up to 5 more (a cold prompt), and a kernel with a writer one call for each of up to 51
  closed conversations (unmeasured; at 27.9 tokens a second and 500 at most, under 18 s each, so up to 15
  more). `memory_off` costs the same as `memory`; `memory_gate` is 188 turns and up to 26 writer calls, 7
  to 20 minutes a run.
- **What it cannot see:** it is scripted text, not speech: no recogniser, no gate, no voiceprint decides
  the confidence and marks; the fixture states them. Scoring is by strings: a right answer in other words
  is a miss ("the day after Friday"), a wrong one that names the right word is a hit, and a reply that
  names the old value while correcting it counts as false. It cannot tell a reply drawn from memory from a
  lucky guess (the control bounds that), and `write` is judged when the first probe is asked, so a kernel
  that writes only after a conversation ends shows no write within a single sitting.

## HaluMem: a public benchmark, on the same kernel

`halumem.py` puts [HaluMem](https://github.com/MemTensor/HaluMem) (EMNLP 2026) to a throwaway kernel. It measures
what a memory keeps, what it updates, what it answers, and how much of that was made up. Its table is public and
takes outside results, for all three tasks and all 20 people.

```sh
python3 -m evals.halumem ~/bench-data/HaluMem-Medium.jsonl --limit 2     # a sample: does it run at all
python3 -m evals.halumem ~/bench-data/HaluMem-Medium.jsonl               # all of it; the same command goes on after a stop
```

- **Only with Sage stopped**, as every eval here.
- **The data** is [on Hugging Face](https://huggingface.co/datasets/IAAR-Shanghai/HaluMem), 34 MB, CC BY-NC-ND 4.0:
  non-commercial use, and no sharing of changed copies. The harness refuses a file inside this repository. The
  results hold the dataset's text, so they stay in `evals/local/` too. Its authors allow
  [publishing code and total scores](https://github.com/MemTensor/HaluMem/issues/13).
- **Both sides of each conversation are the dataset's.** A stand-in model server gives the kernel the dataset's
  reply to each line. Only the memory writer and the questions reach Ollama.
- **Each question is asked of a copy of the kernel's state**, once the conversation is closed and written. So no
  question is remembered, and no answer helps the next.
- **What Sage is told beside the question:** "I'm <name>." The other systems get the name too. The body types, and has no
  voiceprint: what a new person gets.
- **What it writes:** `sage_eval_results.jsonl`, the file HaluMem's own `evaluation.py` reads, and `meta.json`: the
  hashes of the data, kernel, character and harness, and how many lines went unanswered, came back changed by
  the kernel's guards, or were not written to memory in time. Results of two different runs are never mixed.
- **How long:** 1,387 conversations, 30,073 lines, 3,467 questions. About 10 to 17 hours (estimated from the ledger's
  speeds and a run on a fake model; not measured). A stop loses at most the person under way.
- **To score it**, in HaluMem's own checkout: copy the file to `eval/results/memos-sage/memos_eval_results.jsonl` and
  run `python evaluation.py --frame memos --version sage`. The evaluator takes only the names it knows; `memos` is
  just the file's name here. The harness itself scores nothing. The evaluator needs a judge model, GPT-4o for the public table. That costs money and
  sends the dataset's invented text out, nothing of the owner's. A local judge costs nothing, and its scores
  cannot be put beside the table's.

**The rules.** The first complete run is the result, and is published whatever it says. `--limit` is for finding
crashes, never for tuning: what is tried is tried on the practice set below, never on HaluMem. Report the correct, made-up and left-out rates
together: a system that always says "I don't know" makes nothing up.

**The same ruler for a rival.** A rival runs through the same questions if it can be given the dataset's replies, a
moved clock, and a copy of its state for each question. One that talks to Ollama can be given the same stand-in.
Use its own released app and default settings, the same model where it allows, and the same judge. Say
what could not be made equal.

## Practice: where a change to memory is tried, so that HaluMem stays an exam

`practice.py` asks questions of a throwaway kernel after replaying a person's chats, as `halumem.py` does, with the
same stand-in model server. The kernel takes the lines as fast as they come; nothing else of it is changed.

```sh
python3 -m evals.practice retrieval --set own                       # no model at all: about a second a question
python3 -m evals.practice retrieval --data ~/bench-data/longmemeval_s_cleaned.json
python3 -m evals.practice run --data ... -k 4 --model qwen3:4b-instruct   # answers: needs Ollama, Sage stopped
python3 -m evals.practice score --data ... evals/local/practice/practice-*/*
python3 -m evals.practice table evals/local/practice/*.jsonl         # kernels and models side by side, with spread
```

- **The headline needs no model.** `retrieval` says, for each question, whether the line that answers it was **kept**
  in memory, and whether it was **found**: in the prompt Sage would send, at its own size and at 150, 600 and 2,000
  tokens of memory. Word for word: a line counts if a quarter of its runs of five words is there. It judges the memory,
  whatever model reads it. A kernel whose writer is a model gets a stand-in writer that is none: `first` keeps each
  conversation's first five lines, `--best` keeps the answering lines first, a ceiling no writer beats. Neither is the model writer itself: in
  LongMemEval the answering line mostly opens its chat (139 of 250 in the practice set), so `first` flatters there.
- **The answering model is a setting.** `run --model` answers with any model; the memory is written by `--writer`, the
  same for every answering model. `table` puts them side by side. A change that helps only a small model is a setting
  of that model, not of the core.
- **Two question sets, each with a locked twin.** [LongMemEval](https://github.com/xiaowu0162/LongMemEval)-S cleaned
  (MIT, 500 questions; the data stays outside this repository): `practice` and `locked`, 150 each, drawn by a fixed
  seed in `practice_sets.json` before any run, the same share of each question type, 15 unanswerable each, and no
  evidence chat or question in both. And our own (`own`, `own-locked`, 150 each, written by template from ten
  invented people): 50 told, 50 never told, 50 near misses (told of a sister, asked of a brother). LongMemEval has 30
  unanswerable questions in all, too few to show a change in what is made up; these show it. A locked set shows totals
  only, and every use of it is logged in `evals/local/practice/locked.log`.
- **Score: right, made up, said it did not know, always together**, with the spread over at least 4 runs.
  Our own questions are scored by code alone. LongMemEval's by code where its answer allows (a number, a name in the
  reply, "I don't know"), else they stay **undecided** unless `--judge` names a model. A local 4B judge errs on about
  15% of answers and passes 14% of wrong ones (arXiv 2605.12227), more than most gains here. So no judge is the
  default; one is believed only after `sheet` (100 answers, which system wrote them hidden) is marked by hand and
  `agree` shows its agreement and kappa.
- **How long.** With no model: about a second a question of our own and 20 seconds for LongMemEval's (about 250
  lines each); the 150 in about 15 minutes on 4 workers. With a model answering, add the question: about 5 to 10
  seconds. A kernel whose writer is a model adds that writer's time per conversation, about 48 a question.
