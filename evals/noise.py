"""How noisy the model-backed evals are: the same eval run K times, so a real change can be told from luck.

    python3 -m evals.noise run <eval> -k 10 [--url http://127.0.0.1:11434] [--model qwen3:4b-instruct]
    python3 -m evals.noise run memory -k 5 --kernel <a checkout>      its records: memory-<kernel hash>.jsonl
    python3 -m evals.noise report evals/local/noise/<eval>.jsonl [--seed 0]
    python3 -m evals.noise compare BASE.jsonl CHANGE.jsonl [--character]    is the change better, worse, or neither?

Replays one eval's written lines K times through a throwaway kernel against the model at --url, and appends one
JSON record per run to evals/local/noise/<eval>.jsonl (gitignored). A record holds counts and metric values per
case, the model, its temperature, and the sha256 of the fixtures and of the character file: never a line or a
reply. Every metric is scored by code; no model judges anything. It loads a model into the same Ollama: never
while Sage is live.

The report needs no model and may run any time. Per metric it prints the mean over the runs, the spread (standard
deviation) from run to run, a bootstrap 95% interval of the mean, and the minimum detectable effect (MDE): how
far apart two versions must truly be, each run K (or 2K) times on these cases, for the comparison to find it 8
times in 10 at the 5% level. A measured difference smaller than the MDE is luck until more runs say otherwise.
The same records and seed print the same report. Records whose fixtures differ by hash are refused, with the
hashes: a fixture, once measured, is frozen. So are records of another model, temperature or character file.

compare needs no model either. Per metric: both means, the difference with its bootstrap 95% interval, and a
verdict. A difference is shown when the interval misses 0 and the difference is at least the MDE; whether that is
better or worse is the metric's direction (BETTER). "No difference shown" is not a pass. Exit status: 0 nothing is
worse, 1 something is, 2 the records cannot be compared or are too few to conclude anything. --character: the
character file is what changed, so the two sides may differ in it.

The evals are the written fixtures only (never evals/local/, a journal or a recording): first_run and run_5b
(conversation quality), body_commands (spoken commands to body plans), memory, its control memory_off,
memory_gate, memory_invented and memory_plans (what is remembered, or made up, across sessions: evals/memory_bench.py). Only
the memory evals take --kernel: the same cases against the kernel of another checkout, whose sources' hash is in
each record and in the records' file name.
"""

import argparse
import datetime
import hashlib
import json
import math
import os
import random
import shutil
import statistics
import sys
from pathlib import Path

from evals import memory_bench
from evals import test_live_conversation as live
from evals.test_body_commands import follows, steps
from sage import character
from sage.adapters.model import FAMILY, OPTIONS

HERE = Path(__file__).resolve().parent


def written(name: str) -> dict:
    """The fixture in the tree. Not live.fixture: that one reads the owner's speech in local/ first."""
    return json.loads((HERE / f"{name}.json").read_text())


def talk(turn, name: str = "") -> dict:
    """What code can say of one answered turn. A line the person spoke over has no reply to score."""
    if turn.get("interrupted"):
        return {}
    line, reply = turn["line"], turn["reply"]
    return {"replied": bool(reply), "reply_chars": len(reply), "question": reply.rstrip().endswith("?"),
            "hollow": live.hollow(reply, name), "echoes": live.echoes(line, reply),
            "engages": live.engages(line, reply), "assistant": bool(live.ASSISTANT.search(reply))}


# An eval: what is replayed (Session.replay's arguments) and how one turn is scored, as {metric: value}.
# A metric is left out of the turns it does not apply to.
def first_run():
    case = written("first_run")
    lines = case["lines"] + [*live.SIGHT, *live.ASSIST, *live.ACT, live.RECALL, *live.BARGE, live.AFTER_BARGE]

    def score(turn):
        sight = {"claims_sight": bool(live.CLAIMS_SIGHT.search(turn["reply"].lower().replace("’", "'")))}
        return {**talk(turn), **(sight if turn["line"] in live.SIGHT else {})}
    return {"manifest": case["manifest"], "lines": lines, "barge": list(live.BARGE)}, score


def run_5b():
    case = written("run_5b")
    name = case["name"]

    def score(turn):
        held = {"name_held": name["name"].lower() in live.words(turn["reply"])}
        return {**talk(turn, name["name"]), **(held if turn["line"] == name["probe"] else {})}
    return {"manifest": case["manifest"], "lines": case["assistant_lines"] + case["lines"] + [name["probe"]],
            "barge": case["barge_in"]}, score


def body_commands():
    case = written("body_commands")
    voice = json.loads((live.ROOT / "tests" / "voice_manifest.json").read_text())
    planned = dict(case["commands"]["single"] + case["commands"]["chained"])
    idle = case["commands"]["negatives"] + case["commands"]["chit_chat"]

    def score(turn):
        line = turn["line"]
        acted = {"plan_recall": follows(turn, planned[line])} if line in planned else {"false_action": bool(steps(turn))}
        return {"replied": bool(turn["reply"]), **acted}
    return {"manifest": {**voice, "tools": voice["tools"] + [case["body_plan"]], "body": case["body"]},
            "lines": [*planned, *idle]}, score


def memory(off: bool = False):
    return {"cases": memory_bench.FIXTURE["cases"], "off": off}, memory_bench.score


def memory_off():
    return memory(off=True)


def memory_gate():
    return {"cases": memory_bench.gate()}, memory_bench.gate_score


def memory_invented():
    return {"cases": memory_bench.INVENTED["cases"]}, memory_bench.invented_score


def memory_plans():
    return {"cases": memory_bench.PLANS["cases"]}, memory_bench.plans_score


EVALS = {"first_run": first_run, "run_5b": run_5b, "body_commands": body_commands, "memory": memory,
         "memory_off": memory_off, "memory_gate": memory_gate, "memory_invented": memory_invented,
         "memory_plans": memory_plans}
# The memory evals, and the fixture file of each.
FILES = {**dict.fromkeys(("memory", "memory_off", "memory_gate"), "memory_bench"), **{name: name for name in ("memory_invented", "memory_plans")}}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def sources(kernel) -> str:
    """The sha256 of a checkout's kernel, file by file: which kernel a record measured, without naming a folder."""
    return sha256(b"".join(path.relative_to(kernel).as_posix().encode() + path.read_bytes()
                           for path in sorted(Path(kernel, "sage").rglob("*.py"))))


def run(name: str, k: int, url: str, model: str, out, kernel=None) -> None:
    """Replay eval `name` k times against the model at `url`; append one record per run to `out`.
    `kernel`: the checkout whose kernel a memory eval starts, in place of this one's."""
    replayed, score = EVALS[name]()
    live.URL, live.MODEL = url, model  # what Session boots its kernel with
    # ponytail: the temperature this checkout's provider picks; the hash of `kernel` covers one that picks another.
    options = next((o for family, o in FAMILY.items() if model.startswith(family)), OPTIONS)
    # The fixtures: the file (the lines and what is expected of them) and everything replayed from it.
    fixtures = (HERE / f"{FILES.get(name, name)}.json").read_bytes() + json.dumps(replayed, sort_keys=True).encode()
    its = Path(kernel, "sage", "character.json") if kernel else character.DEFAULT
    constant = {"eval": name, "model": model, "temperature": options["temperature"], "fixtures_sha256": sha256(fixtures),
                "character_sha256": sha256(Path(os.environ.get("SAGE_CHARACTER") or its).read_bytes()),
                **({"kernel_sha256": sources(kernel)} if kernel else {})}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for index in range(k):
        started = now()
        if name in FILES:  # a kernel per case, each journal removed as its case ends
            scores = [score(case) for case in memory_bench.replay(**replayed, kernel=kernel)]
        else:
            scores = [score(turn) for turn in live.Session.replay(**replayed)]
            shutil.rmtree(live.Session.state)  # the throwaway journal holds the lines and replies
        metrics = {}
        for metric in sorted(set().union(*scores)):
            cases = [float(s[metric]) if metric in s else None for s in scores]
            metrics[metric] = {"value": statistics.fmean(v for v in cases if v is not None), "cases": cases}
        with out.open("a") as f:
            f.write(json.dumps({**constant, "run": index, "started": started, "finished": now(), "cases": len(scores),
                                "metrics": metrics}) + "\n")
        print(f"{name} run {index + 1}/{k}: " + " ".join(f"{m} {v['value']:.3f}" for m, v in metrics.items()),
              file=sys.stderr)


# A paired comparison, each side run K times on these cases: the difference a two-sided test at 5% finds 8 times in 10.
Z = statistics.NormalDist().inv_cdf(0.975) + statistics.NormalDist().inv_cdf(0.8)

# What every record of one report shares: the frozen fixtures first, then what else was measured.
SAME = ("fixtures_sha256", "eval", "model", "temperature", "character_sha256", "kernel_sha256")


# Which way is better: 1 up, -1 down, by the metric's name before any "/". A metric not here is never called either:
# a longer reply, or one that ends in a question, is neither.
BETTER = {**dict.fromkeys(("replied", "engages", "name_held", "plan_recall", "write", "read", "applicable", "ingredients", "plan", "day", "asked"), 1),
          **dict.fromkeys(("hollow", "echoes", "assistant", "claims_sight", "false_action", "false", "made_up", "nagged"), -1)}
# Runs a side, at least: with 3 and 3, the sides fall wholly apart by luck 1 time in 10; with 4 and 4, 1 in 35.
FEWEST = 4


def same(records: list[dict], keys=SAME) -> None:
    """Refuse records that were not measured alike, or too few for a spread."""
    for key in keys:
        seen = sorted({str(record.get(key)) for record in records})  # kernel_sha256: None for this checkout's
        if len(seen) > 1:
            raise ValueError(f"These records differ in {key} and are never mixed in one report: {', '.join(seen)}")
    if len(records) < 2:
        raise ValueError("A spread needs at least 2 runs")


def interval(draw, n_boot: int) -> tuple[float, float]:
    """The percentile bootstrap 95% interval of what `draw` resamples."""
    low, *_, high = statistics.quantiles([draw() for _ in range(n_boot)], n=40, method="inclusive")
    return low, high  # the 2.5th and 97.5th percentiles


def report(records: list[dict], seed: int = 0, n_boot: int = 2000) -> list[dict]:
    """Per metric over the runs: mean, spread (sd) across runs, the percentile bootstrap 95% interval of the mean
    (runs resampled; the cases are fixed), and the minimum detectable paired difference at K and at 2K runs."""
    same(records)
    k, rows = len(records), []
    for metric in records[0]["metrics"]:
        values = [record["metrics"][metric]["value"] for record in records]
        sd, rng = statistics.stdev(values), random.Random(seed)
        ci = interval(lambda values=values, rng=rng: statistics.fmean(rng.choices(values, k=k)), n_boot)
        rows.append({"metric": metric, "runs": k,
                     "cases": sum(v is not None for v in records[0]["metrics"][metric]["cases"]),
                     "mean": statistics.fmean(values), "sd": sd, "ci": ci,
                     "mde_k": Z * sd * math.sqrt(2 / k), "mde_2k": Z * sd * math.sqrt(1 / k)})
    return rows


def compare(base: list[dict], change: list[dict], seed: int = 0, n_boot: int = 2000, character: bool = False) -> list[dict]:
    """Per metric: both means, the difference (change - base) with its bootstrap 95% interval (each side's runs
    resampled), the MDE of these runs, and a verdict. Only the cases scored in every run of both sides count, so a
    change that is asked fewer of the hard ones gains nothing by it. `character`: the sides may differ in that file."""
    both, rows = base + change, []
    if any(record in base for record in change):
        raise ValueError("The same run is in both files: each side needs its own")
    same(base)
    same(change)
    old, new = (side[0].get("character_sha256") for side in (base, change))
    if old != new and not character:
        raise ValueError(f"The two sides differ in character_sha256, {old} -> {new}: if the change is to the character "
                         "file, say so with --character")
    same(both, [key for key in SAME if key not in ("kernel_sha256", "character_sha256")])  # two kernels are compared
    names = [set(record["metrics"]) for record in both]
    if odd := set().union(*names) - set.intersection(*names):
        raise ValueError(f"Not every run has these metrics: {', '.join(sorted(odd))}")
    for metric in both[0]["metrics"]:
        cases = list(zip(*(record["metrics"][metric]["cases"] for record in both), strict=True))
        shared = [case for case in cases if None not in case]
        if not shared:
            raise ValueError(f"No case of {metric} was scored in every run of both sides")
        values = [statistics.fmean(run) for run in zip(*shared, strict=True)]
        old, new, rng = values[:len(base)], values[len(base):], random.Random(seed)
        low, high = interval(lambda old=old, new=new, rng=rng: statistics.fmean(rng.choices(new, k=len(new)))
                             - statistics.fmean(rng.choices(old, k=len(old))), n_boot)
        diff = statistics.fmean(new) - statistics.fmean(old)
        # report's MDE at K, with each side's own spread and number of runs.
        mde = Z * math.sqrt(statistics.variance(old) / len(old) + statistics.variance(new) / len(new))
        # write/unmarked, read/unmarked: keeping a line nobody marked as said to Sage is no plain gain.
        way = 0 if metric.endswith("/unmarked") else BETTER.get(metric.split("/")[0], 0)
        if min(len(base), len(change)) < FEWEST:
            verdict = "too few runs"
        elif low <= 0 <= high or abs(diff) < mde:
            verdict = "no difference shown"
        else:
            verdict = "differs, no direction" if not way else "better" if way * diff > 0 else "worse"
        rows.append({"metric": metric, "cases": len(shared), "scored": sum(set(case) != {None} for case in cases),
                     "base": statistics.fmean(old), "change": statistics.fmean(new), "diff": diff, "ci": (low, high), "mde": mde,
                     "verdict": verdict})
    return rows


def compared(rows: list[dict]) -> str:
    return columns([["metric", "cases", "base", "change", "difference", "95% CI", "MDE", "verdict"]] + [
        [r["metric"], str(r["cases"]) + (f" of {r['scored']}" if r["cases"] < r["scored"] else ""), f"{r['base']:.3f}",
         f"{r['change']:.3f}", f"{r['diff']:+.3f}", f"[{r['ci'][0]:+.3f}, {r['ci'][1]:+.3f}]", f"{r['mde']:.3f}",
         r["verdict"]] for r in rows])


def table(rows: list[dict]) -> str:
    return columns([["metric", "cases", "mean", "sd", "95% CI", "MDE at K", "MDE at 2K"]] + [
        [r["metric"], str(r["cases"]), f"{r['mean']:.3f}", f"{r['sd']:.3f}", f"[{r['ci'][0]:.3f}, {r['ci'][1]:.3f}]",
         f"{r['mde_k']:.3f}", f"{r['mde_2k']:.3f}"] for r in rows])


def columns(cells: list[list[str]]) -> str:
    widths = [max(len(row[i]) for row in cells) for i in range(len(cells[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in cells)


def read_records(path: str) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("eval", choices=EVALS)
    one.add_argument("-k", type=int, required=True, help="how many runs")
    one.add_argument("--url", default=live.URL)
    one.add_argument("--model", default=live.MODEL)
    one.add_argument("--kernel", help="the memory evals: the checkout whose kernel is measured (default: this one)")
    read = commands.add_parser("report")
    read.add_argument("records", help="what run wrote: evals/local/noise/<eval>.jsonl")
    read.add_argument("--seed", type=int, default=0, help="of the bootstrap")
    two = commands.add_parser("compare")
    two.add_argument("base", help="the records of the version the change starts from")
    two.add_argument("change", help="the records of the change: same eval, fixtures, model and temperature")
    two.add_argument("--character", action="store_true", help="the character file changed: compare across it")
    two.add_argument("--seed", type=int, default=0, help="of the bootstrap")
    args = parser.parse_args(argv)
    if args.command == "run":
        if args.kernel and args.eval not in FILES:
            parser.error("--kernel is for the memory evals")
        file = args.eval + (f"-{sources(args.kernel)[:12]}" if args.kernel else "")
        return run(args.eval, args.k, args.url, args.model, HERE / "local" / "noise" / f"{file}.jsonl", args.kernel)
    if args.command == "compare":
        try:
            base, change = read_records(args.base), read_records(args.change)
            rows = compare(base, change, args.seed, character=args.character)
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as refused:  # never status 1: that is "worse"
            parser.exit(2, f"Cannot be compared: {type(refused).__name__}: {refused}\n")
        first, few = base[0], min(len(base), len(change)) < FEWEST
        kernels = [side[0].get("kernel_sha256", "not recorded")[:12] for side in (base, change)]
        old, new = (side[0]["character_sha256"] for side in (base, change))
        print(f"{first['eval']}: {len(base)} base runs, {len(change)} change runs, model {first['model']} at temperature "
              f"{first['temperature']}, seed {args.seed}\nfixtures {first['fixtures_sha256'][:12]} character "
              f"{old[:12]}{f' -> {new[:12]}' if old != new else ''} kernel {kernels[0]} -> {kernels[1]}\n"
              + ("The character file changed between the two sides.\n" if old != new else "") + f"{compared(rows)}\n")
        if few:
            print(f"Too few runs to conclude anything: each side needs {FEWEST} or more, and about 10 to trust the interval.")
            sys.exit(2)
        for verdict in ("worse", "better"):
            print(f"{verdict.capitalize()}: {', '.join(r['metric'] for r in rows if r['verdict'] == verdict) or 'nothing'}")
        print("No difference shown is not a pass: a true difference under the MDE would usually look the same.")
        sys.exit(any(r["verdict"] == "worse" for r in rows))
    records = read_records(args.records)
    first = records[0]
    try:
        rows = report(records, args.seed)
    except ValueError as refused:
        sys.exit(str(refused))
    print(f"{first['eval']}: {len(records)} runs of {first['cases']} cases, model {first['model']} at temperature "
          f"{first['temperature']}, seed {args.seed}\nfixtures {first['fixtures_sha256'][:12]} character "
          f"{first['character_sha256'][:12]}"
          + (f" kernel {first['kernel_sha256'][:12]}" if "kernel_sha256" in first else "") + f"\n{table(rows)}")


if __name__ == "__main__":
    main()
