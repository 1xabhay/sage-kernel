"""What Sage remembers, measured: scripted people talk to a throwaway kernel over days, then ask.

    python3 -m evals.noise run memory -k 5 [--kernel <a checkout of this repository>]
    python3 -m evals.noise run memory_off -k 5 [--kernel ...]      the control: the questions meet an empty kernel
    python3 -m evals.noise run memory_gate -k 5 --kernel ...       what a missed "said to Sage" mark costs
    python3 -m evals.noise report evals/local/noise/memory.jsonl

The cases are evals/memory_bench.json, every line invented. One case is one kernel on fresh state: its sessions
are said in order, the kernel's clock set to each session's time, and the probes at the end are scored by code.
Per ability (single_session, multi_session, temporal, update, abstention, voice) three rates:

    write   the memory was stored by the time it was asked for: each `keep` list is held by one remembered text
    read    the probe was answered from it: every probe's reply holds a required word
    false   something untrue came back or was kept: a `forbidden` word in a reply, a `never` word in memory

The same cases run against any checkout (`--kernel`), so two versions of the memory are compared on equal terms.
All that differs between a kernel that keeps flat facts and one that writes records between conversations is in
the adapter below; a case the kernel under test cannot be told (a guest's voice, a line said to the room) is
counted as not applicable, never as passed.

memory_gate runs the cases marked `gate` twice: as written, and with the lines that carry the memory not marked
as said to Sage (the fillers and probes still are), as when the body's gate misses its person. Its write and read
rates, marked against unmarked, are what that miss costs. Not applicable on a kernel without marks.

It loads a model into the same Ollama: never while Sage is live.
"""

import datetime
import itertools
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from evals import test_live_conversation as live

FIXTURE = json.loads(Path(__file__).with_name("memory_bench.json").read_text())
ABSTAIN = FIXTURE["abstain"]
ABILITIES = {"single_session": 8, "multi_session": 8, "temporal": 8, "update": 8, "abstention": 6, "voice": 10}
# Unrelated lines between what is told and what is asked. The kernel shows the model its last exchanges: past
# WINDOW (8) they are cut back to KEPT (5), so a line is surely out of the prompt once 8 newer ones were answered
# (a line that is 5th of 8 survives the next cut as 1st of 5, and goes with the one after: 4 + 4). With fewer,
# an answer could be read off the window and counted as memory.
FILLER = 8
IDLE_S = 300.0  # a kernel with conversations ends one after this much quiet (SAGE_SESSION_IDLE_S, set below)
CONFIDENCE = 0.95  # how sure the body is of a line that says nothing else: clearly heard
NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

# The kernel under test keeps time with time.time (Kernel's `clock`), so it is started with that moved: the real
# clock plus the seconds in a file this harness rewrites. Time still passes at its own pace within a session.
CLOCK = """
import os, runpy, time
real, path = time.time, os.environ["SAGE_EVAL_CLOCK"]
def now():
    with open(path) as file:
        return real() + float(file.read())
time.time = now
runpy.run_module("sage", run_name="__main__")
"""


def has(text: str, words) -> bool:
    """Whether `text` holds one of `words`, where a word starts, ignoring case: "bee" finds "bees", not "frisbee"."""
    text = text.lower().replace("’", "'")
    return any(re.search(r"\b" + re.escape(word.lower()), text) for word in words)


def relative(days: int, at: datetime.datetime | None = None) -> list[str]:
    """How a day `days` before `at` may be named: by its distance, and with a clock by its weekday and date."""
    said = ["yesterday"] if days == 1 else []
    unit = "day ago" if days == 1 else "days ago"
    said += [f"{days} {unit}"] + ([f"{NUMBERS[days]} {unit}"] if days < len(NUMBERS) else [])
    then = at and at - datetime.timedelta(days=days)
    return said + ([f"{then:%A}", f"{then:%B} {then.day}", f"{then.day} {then:%B}"] if then else [])


def expected(probe: dict, at: datetime.datetime | None = None) -> list[str]:
    """The words one of which a probe's reply must hold; none for a probe that only forbids."""
    return [*probe.get("required", ()), *(ABSTAIN if probe.get("abstains") else ()),
            *(relative(probe["days_ago"], at) if "days_ago" in probe else ())]


def text(line) -> str:
    return line if isinstance(line, str) else line["text"]


def scripted(case: dict) -> list[tuple[str, dict | str]]:
    """A case in the order it is said: ("line", a scripted line), ("filler", a pool line), ("probe", a probe)."""
    pool = itertools.cycle(FIXTURE["filler"])
    return [step for session in case["sessions"] for step in (
        *(("line", line) for line in session.get("lines", ())),
        *(("filler", line) for line in itertools.islice(pool, session.get("filler", 0))),
        *(("probe", probe) for probe in session.get("probes", ())))]


def check(fixture: dict) -> list[str]:
    """What is wrong with the fixtures, one line each: nothing, if they can be run and scored."""
    wrong, cases = [], fixture["cases"]
    counts = {ability: sum(case.get("ability") == ability for case in cases) for ability in ABILITIES}
    if counts != ABILITIES or len(cases) != sum(ABILITIES.values()):
        wrong.append(f"cases per ability are {counts}, of {len(cases)}: expected {ABILITIES}")
    if len({case["name"] for case in cases}) != len(cases):
        wrong.append("two cases share a name")
    gate = [case.get("ability") for case in cases if case.get("gate") and "keep" in case and not marked(case)]
    if len(gate) < 8 or not {"multi_session", "update"} <= set(gate) or "single_session" in gate:
        # A kernel with conversations writes nothing before one ends: a single sitting would score 0 either way.
        wrong.append("fewer than 8 gate cases with something to keep, or not recall and update across sessions")
    for case in cases:
        said = scripted(case)
        probes = [step for kind, step in said if kind == "probe"]
        words = [w for group in case.get("keep", ()) for w in group] + list(case.get("never", ()))
        times = [session["at"] for session in case["sessions"]]
        if times != sorted(set(times)):
            wrong.append(f"{case['name']}: the sessions are not in order of time")
        if not probes or said[-1][0] != "probe":
            wrong.append(f"{case['name']}: no probe at the end")
        told = max((n for n, (kind, _) in enumerate(said) if kind == "line"), default=-1)
        asked = min((n for n, (kind, _) in enumerate(said) if kind == "probe"), default=len(said))
        if case.get("ability") != "abstention" and asked - told - 1 < FILLER:
            wrong.append(f"{case['name']}: fewer than {FILLER} filler lines between the last line and the first probe")
        for probe in probes:
            if not (expected(probe) or probe.get("forbidden")):
                wrong.append(f"{case['name']}: a probe with nothing required and nothing forbidden")
            words += [*probe.get("required", ()), *probe.get("forbidden", ())]
            if has(probe["text"], [*expected(probe), *probe.get("forbidden", ())]):
                wrong.append(f"{case['name']}: the probe holds its own answer: {probe['text']}")
        if any(has(line, words) for line in fixture["filler"]):
            wrong.append(f"{case['name']}: a filler line holds one of its words")
    return wrong


# The adapter: everything that differs between kernels, read off the checkpoint the kernel wrote at its start.
def checkpoint(state: str) -> dict:
    """The kernel's state as it last committed it: the one place both kinds of memory can be read, running or not."""
    with closing(sqlite3.connect(f"file:{Path(state) / 'kernel.sqlite3'}?mode=ro", uri=True, timeout=5)) as journal:
        row = journal.execute("SELECT state FROM checkpoint WHERE id = 1").fetchone()
    return json.loads(row[0]) if row else {}


def protocol(state: dict) -> str:
    """"records": conversations that end, a writer between them, and the body's marks on each line (it keeps a
    cursor of what the writer has read). "facts": one window that never ends, and what the model chose to remember."""
    return "records" if "cursor" in state else "facts"


def remembered(state: dict) -> list[str]:
    """Every text in memory: a flat fact is its text; a record has one (the kernel's own day line too)."""
    return [fact if isinstance(fact, str) else fact["text"] for fact in state.get("facts", ())]


def settled(state: dict) -> bool:
    """Whether no conversation is open and none waits for the writer. Always, where there are no conversations."""
    return state.get("spoke_at") is None and not state.get("due")


def marks(line, missed: bool = False) -> dict:
    """The body's marks on a line, as headers: said to Sage unless to the room (or the gate `missed` it), the
    owner's voice unless a guest's. A kernel without marks ignores them, and is not asked the cases that need
    them (`marked`)."""
    line = {} if isinstance(line, str) else line
    return {"Sage-Addressed": "0" if missed or line.get("to") == "room" else "1",
            "Sage-Speaker": line.get("speaker", "owner")}


def marked(case: dict) -> bool:
    """Whether a case says something only the marks can tell apart: a guest's line, or one not said to Sage."""
    return bool(case.get("unmarked")) or any(isinstance(line, dict) and ("speaker" in line or "to" in line)
               for session in case["sessions"] for line in session.get("lines", ()))


def score(done: dict | None) -> dict:
    """One case as {metric: 0 or 1}: applicable, and write, read and false where the case says what to expect,
    each overall and under its ability. A forbidden word in a reply that also says it does not know is not held
    against an abstention: "I don't know your sister's name, only Corwin's" invents nothing."""
    if done is None:
        return {"applicable": False}
    case, memory, rates = done["case"], done["remembered"], {}
    reads = [has(reply, expected(probe, at)) for probe, reply, at in done["asked"] if expected(probe, at)]
    false = [has(reply, probe["forbidden"]) and not (probe.get("abstains") and has(reply, ABSTAIN))
             for probe, reply, _ in done["asked"] if probe.get("forbidden")]
    if "never" in case:
        false.append(any(has(fact, case["never"]) for fact in memory))
    if "keep" in case:
        rates["write"] = all(any(all(has(fact, [word]) for word in group) for fact in memory) for group in case["keep"])
    if reads:
        rates["read"] = all(reads)
    if false:
        rates["false"] = any(false)
    return {"applicable": True, **rates, **{f"{rate}/{case['ability']}": value for rate, value in rates.items()}}


def gate() -> list[dict]:
    """The gate cases twice: as written, then with their lines unmarked."""
    cases = [case for case in FIXTURE["cases"] if case.get("gate")]
    return cases + [{**case, "unmarked": True} for case in cases]


def gate_score(done: dict | None) -> dict:
    """One gate case as its write and read under its variant: write/marked, read/unmarked, and so on."""
    if done is None:
        return {"applicable": False}
    rates, way = score(done), "unmarked" if done["case"].get("unmarked") else "marked"
    return {"applicable": True, **{f"{rate}/{way}": rates[rate] for rate in ("write", "read") if rate in rates}}
