"""How noisy the model-backed evals are: the same eval run K times, so a real change can be told from luck.

    python3 -m evals.noise run <eval> -k 10 [--url http://127.0.0.1:11434] [--model qwen3:4b-instruct]

Replays one eval's written lines K times through a throwaway kernel against the model at --url, and appends one
JSON record per run to evals/local/noise/<eval>.jsonl (gitignored). A record holds counts and metric values per
case, the model, its temperature, and the sha256 of the fixtures and of the character file: never a line or a
reply. Every metric is scored by code; no model judges anything. It loads a model into the same Ollama: never
while Sage is live.

The evals are the written fixtures only (never evals/local/, a journal or a recording): first_run and run_5b
(conversation quality), body_commands (spoken commands to body plans).
"""

import argparse
import datetime
import hashlib
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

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


EVALS = {"first_run": first_run, "run_5b": run_5b, "body_commands": body_commands}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def run(name: str, k: int, url: str, model: str, out) -> None:
    """Replay eval `name` k times against the model at `url`; append one record per run to `out`."""
    replayed, score = EVALS[name]()
    live.URL, live.MODEL = url, model  # what Session boots its kernel with
    options = next((o for family, o in FAMILY.items() if model.startswith(family)), OPTIONS)  # as the provider picks
    # The fixtures: the file (the lines and what is expected of them) and everything replayed from it.
    fixtures = (HERE / f"{name}.json").read_bytes() + json.dumps(replayed, sort_keys=True).encode()
    constant = {"eval": name, "model": model, "temperature": options["temperature"], "fixtures_sha256": sha256(fixtures),
                "character_sha256": sha256(Path(os.environ.get("SAGE_CHARACTER") or character.DEFAULT).read_bytes())}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for index in range(k):
        started = now()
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


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("eval", choices=EVALS)
    one.add_argument("-k", type=int, required=True, help="how many runs")
    one.add_argument("--url", default=live.URL)
    one.add_argument("--model", default=live.MODEL)
    args = parser.parse_args(argv)
    run(args.eval, args.k, args.url, args.model, HERE / "local" / "noise" / f"{args.eval}.jsonl")


if __name__ == "__main__":
    main()
