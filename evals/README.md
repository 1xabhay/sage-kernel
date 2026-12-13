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

Never run `evals/` or `bench/` while Sage is live: they load a model into the same Ollama.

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
