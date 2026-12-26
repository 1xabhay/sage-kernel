"""How a journal's heard lines fall into conversations (design 3-memory §4): counts only, never a heard line.

    python3 evals/memory.py sessions <journal.sqlite3> [--idle 300] [--cap 40] [--hours N]

Under the kernel's rule (policy.rest: closed `--idle` seconds after the last line said to Sage, or at `--cap` such
lines), against one window that never ends; and what share of the lines is remembered (policy.memorable). No model: it
may run any time. A journal from before the body's marks (protocol v1.6) has none, so its lines are replayed through
the body's gate, without the confidence, face and TV signals the journal never kept: the gate then answers more than
it would live, and the conversations come out longer than they will be.
"""

import argparse
import json
import math
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sage import policy


def heard(path: Path, hours: float | None = None) -> list[tuple[float, dict]]:
    """The journal's heard lines, oldest first: (when, the submitted row's body with `replied`: when its reply
    was delivered and its text, or None, for the gate's replay). Opened read-only."""
    with closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)) as journal:
        newest = journal.execute("SELECT max(at) FROM journal").fetchone()[0] or 0
        rows = journal.execute("SELECT kind, turn_id, body, at FROM journal WHERE at >= ? AND kind IN "
                               "('submitted', 'reply') ORDER BY sequence", (newest - hours * 3600 if hours else 0,)).fetchall()
    replies = {turn_id: (at, json.loads(body).get("text", "")) for kind, turn_id, body, at in rows if kind == "reply"}
    return [(at, {**json.loads(body), "replied": replies.get(turn_id)}) for kind, turn_id, body, at in rows
            if kind == "submitted"]


def gated(lines) -> list[tuple[float, dict]] | None:
    """`lines` with the mark the body's gate would have given each, for a journal that has none. None when the
    gate is not here to ask (the kernel's image holds no device code)."""
    sys.path.insert(0, str(ROOT / "devices" / "common" / "sage_device"))
    try:
        from sage_device import gate
    except ImportError:
        return None
    name = policy.NAME.lower()
    state, spoke, asked, out = gate.Attention(), -math.inf, False, []
    for at, body in lines:
        signals = gate.Signals(now=at, spoke_at=spoke, asked=asked and at - spoke < gate.CLOSE_S,
                               named=lambda word: word.removesuffix("'s") == name)
        outcome, _, state = gate.attend(body["text"], signals, state)
        if outcome == gate.ANSWER and body["replied"]:
            spoke, asked = body["replied"][0], body["replied"][1].rstrip().endswith("?")
        out.append((at, {**body, "addressed": outcome == gate.ANSWER}))
    return out


def conversations(times, idle: float, cap: int | None) -> list[int]:
    """How many lines each conversation holds, the lines said to Sage at `times`: policy.rest and submit's cap."""
    lengths, last = [], None
    for at in times:
        if last is None or at - last > idle or (cap and lengths[-1] >= cap):
            lengths.append(0)
        lengths[-1] += 1
        last = at
    return lengths


def _spread(lengths) -> dict:
    ordered = sorted(lengths)

    def at(q: float) -> int:
        return ordered[min(len(ordered) - 1, int(len(ordered) * q))] if ordered else 0
    return {"conversations": len(ordered), "median": at(0.5), "p90": at(0.9), "longest": at(1)}


def sessions(lines, idle: float = policy.SESSION_IDLE_S, cap: int = policy.SESSION_TURNS) -> dict:
    """The counts: every heard line as one never-ending window, then cut by pauses alone (what a silence rule over
    all lines would give), then the kernel's rule over the lines said to Sage, and the share remembered."""
    said = [(at, body) for at, body in lines if body.get("addressed") or (body.get("input") or {}).get("medium") == "text"]
    ruled = conversations([at for at, _ in said], idle, cap)
    kept = sum(bool(policy.memorable({**body, "addressed": True}) and policy._told(body["text"])) for _, body in said)
    return {"heard_lines": len(lines), "today_one_window": len(lines),
            "pauses_over_all_lines": _spread(conversations([at for at, _ in lines], idle, None)),
            "said_to_sage": len(said), "rule_without_cap": _spread(conversations([at for at, _ in said], idle, None)),
            "rule": {**_spread(ruled), "closed_at_cap": sum(length >= cap for length in ruled),
                     "one_line": sum(length == 1 for length in ruled)},
            "kept_lines": kept, "kept_share_of_heard": round(kept / len(lines), 3) if lines else 0.0}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("sessions")
    one.add_argument("journal", type=Path)
    one.add_argument("--idle", type=float, default=policy.SESSION_IDLE_S)
    one.add_argument("--cap", type=int, default=policy.SESSION_TURNS)
    one.add_argument("--hours", type=float)
    args = parser.parse_args(argv)
    lines = heard(args.journal, args.hours)
    marks = "the journal's own"
    if not any("addressed" in body for _, body in lines):
        replayed = gated(lines)
        marks = "the gate, replayed without confidence, face or TV" if replayed else "none: every line counted as said to Sage"
        lines = replayed or [(at, {**body, "addressed": True}) for at, body in lines]
    print(json.dumps({"marks": marks, "idle_s": args.idle, "cap": args.cap, **sessions(lines, args.idle, args.cap)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
