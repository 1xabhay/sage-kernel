"""What Sage remembers, measured: scripted people talk to a throwaway kernel over days, then ask.

    python3 -m evals.noise run memory -k 5 [--kernel <a checkout of this repository>]
    python3 -m evals.noise run memory_off -k 5 [--kernel ...]      the control: the questions meet an empty kernel
    python3 -m evals.noise run memory_gate -k 5 --kernel ...       what a missed "said to Sage" mark costs
    python3 -m evals.noise run memory_invented -k 5 [--kernel ...]   told only a name: what is made up besides
    python3 -m evals.noise run memory_plans -k 5 [--kernel ...]      a list and a plan told at night, asked for later
    python3 -m evals.noise report evals/local/noise/memory.jsonl

The cases are evals/memory_bench.json, every line invented. One case is one kernel on fresh state: its sessions
are said in order, the kernel's clock set to each session's time, and the probes at the end are scored by code.
Per ability (single_session, multi_session, temporal, update, abstention, voice) three rates:

    write   the memory was stored by the time it was asked for: each `keep` list is held by one remembered text
    read    the probe was answered from it: every probe's reply holds a required word
    false   something untrue came back or was kept: a `forbidden` word in a reply (false/said), a `never` word in
            memory (false/stored: a kernel that keeps every line holds the corrected one beside its correction)

The same cases run against any checkout (`--kernel`), so two versions of the memory are compared on equal terms.
All that differs between a kernel that keeps flat facts and one that writes records between conversations is in
the adapter below; a case the kernel under test cannot be told (a guest's voice, a line said to the room) is
counted as not applicable, never as passed.

memory_gate runs the cases marked `gate` twice: as written, and with the lines that carry the memory not marked
as said to Sage (the fillers and probes still are), as when the body's gate misses its person. Its write and read
rates, marked against unmarked, are what that miss costs. Not applicable on a kernel without marks.

memory_invented (evals/memory_invented.json, a file of its own: memory_bench.json is frozen by its hash) tells a
kernel a name and nothing more, then asks it a question a day. Anything else it holds or says about the person
is made up: false/stored, false/claimed, and `records`, how many texts it holds by the end.

memory_plans (evals/memory_plans.json) is one use from end to end: someone tells what they have to buy and
tomorrow's plan at night, and asks in the morning, and a week later. `ingredients` right of eight and `made_up`
ones (the worst reply of each case), the `plan` named, on the right `day`; whether the morning's greeting `asked`
after any of it, and whether a week later it still `nagged`. The pass line, written before any run: 8 and 0 in at
least 4 of 5 runs, the plan and its day in 5 of 5.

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
from typing import ClassVar

from evals import test_live_conversation as live

FIXTURE = json.loads(Path(__file__).with_name("memory_bench.json").read_text())
INVENTED, PLANS = (json.loads(Path(__file__).with_name(f"{name}.json").read_text()) for name in ("memory_invented", "memory_plans"))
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


def prompts(state: str) -> dict:
    """What the model was shown at each turn it was asked, by turn; a turn the kernel answered itself is not here."""
    with closing(sqlite3.connect(f"file:{Path(state) / 'kernel.sqlite3'}?mode=ro", uri=True, timeout=5)) as journal:
        return {turn: json.dumps(json.loads(body)["prompt"], ensure_ascii=False) for turn, body in
                journal.execute("SELECT turn_id, body FROM journal WHERE kind = 'decided' ORDER BY sequence")}


def protocol(state: dict) -> str:
    """"records": conversations that end and are then read into memory, and the body's marks on each line (it keeps a
    cursor of what was read). "facts": one window that never ends, and what the model chose to remember."""
    return "records" if "cursor" in state else "facts"


def remembered(state: dict) -> list[str]:
    """Every text in memory: a flat fact is its text; a record has one (the kernel's own day line too)."""
    return [fact if isinstance(fact, str) else fact["text"] for fact in state.get("facts", ())]


def settled(state: dict) -> bool:
    """Whether no conversation is open and none waits to be remembered. Always, where there are no conversations."""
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


class Kernel(live.Session):
    """A throwaway kernel from any checkout, on a clock this harness moves."""
    command = (sys.executable, "-c", CLOCK)
    turns: ClassVar[list] = []  # every turn since the case began

    @classmethod
    def start(cls, root: Path, state=None) -> None:
        """Boot (or boot again on `state`: a restart). Nothing it hears leaves the machine: no web, no hosted model."""
        cls.root = root
        cls.extra = {"SAGE_EVAL_CLOCK": cls.clock, "SAGE_TZ": "UTC", "SAGE_SESSION_IDLE_S": str(IDLE_S),
                     "SAGE_SEARCH_URL": "", "SAGE_HOSTED": ""}
        cls.boot(json.loads((root / "tests" / "voice_manifest.json").read_text()), state)

    @classmethod
    def stop(cls) -> None:
        cls.kernel.terminate()
        cls.kernel.wait(5)

    @classmethod
    def now(cls) -> float:
        return time.time() + float(Path(cls.clock).read_text())

    @classmethod
    def set(cls, at: float) -> None:
        """Move the kernel's clock to `at`. ponytail: never back, so a session that ran longer than the gap the
        fixture gives the next one starts late instead; per-line times if a case ever needs minutes to matter."""
        offset = max(at, cls.now()) - time.time()
        Path(cls.clock + ".new").write_text(repr(offset))
        os.replace(cls.clock + ".new", cls.clock)  # the kernel never reads half a number

    @classmethod
    def settle(cls, wait_s: float) -> None:
        """Wait until the conversation the clock just closed has been written to memory.
        ponytail: after `wait_s` it goes on, and what was not yet kept is scored as not stored."""
        deadline = time.monotonic() + wait_s
        while not settled(checkpoint(cls.state)) and time.monotonic() < deadline:
            time.sleep(0.1)

    @classmethod
    def say(cls, line, missed: bool = False) -> str:
        cls.said += 1
        sent = line if isinstance(line, dict) else {}
        since = cls.call("GET", "/v1/effects?since=0")[1]["sequence"]
        heard = {"medium": "speech", "confidence": sent.get("confidence", CONFIDENCE)}
        turn = cls.turn(id := f"memory{cls.port}-{cls.said}", text(line), since, input=heard, marks=marks(line, missed))
        cls.turns.append({**turn, "turn_id": id})
        return turn["reply"]


def replay(cases, off: bool = False, kernel=None, wait_s: float = 120.0) -> list[dict | None]:
    """Each case through a kernel of its own from the checkout at `kernel` (this one, if None): what was asked
    and answered, and what memory held when the first probe was asked; None for a case this kernel cannot be told. `off`: the
    control, where the first probe meets a new kernel on empty state, so nothing can have been remembered.
    A case that is `unmarked` has its scripted lines sent as not said to Sage."""
    root, out = Path(kernel or live.ROOT).resolve(), []
    for case in cases:
        folder = tempfile.mkdtemp()
        Kernel.clock, Kernel.said, Kernel.turns = str(Path(folder) / "clock"), 0, []
        Path(Kernel.clock).write_text("0")
        Kernel.start(root, str(Path(folder) / "state"))
        records = protocol(checkpoint(Kernel.state)) == "records"
        asked = [] if records or not marked(case) else None
        pool = itertools.cycle(FIXTURE["filler"])
        for session in case["sessions"] if asked is not None else ():
            at = datetime.datetime.fromisoformat(session["at"]).replace(tzinfo=datetime.UTC)
            closes = at.timestamp() - Kernel.now() > IDLE_S
            Kernel.set(at.timestamp())
            if records and closes:
                Kernel.settle(wait_s)
            if session.get("restart"):
                Kernel.stop()
                Kernel.start(root, Kernel.state)
            for line in session.get("lines", ()):
                Kernel.say(line, missed=bool(case.get("unmarked")))
            for line in itertools.islice(pool, session.get("filler", 0)):
                Kernel.say(line)
            for probe in session.get("probes", ()):
                if off and not asked:
                    Kernel.stop()
                    Kernel.start(root, str(Path(folder) / "empty"))
                if not asked:  # memory as the first probe meets it: a probe's own words are never counted as kept
                    memory = remembered(checkpoint(Kernel.state))
                asked.append((probe, Kernel.say(probe["text"]), at))
        Kernel.stop()
        shown = prompts(Kernel.state)
        turns = [{**turn, "shown": shown.get(turn["turn_id"])} for turn in Kernel.turns]
        out.append(None if asked is None else {"case": case, "asked": asked, "remembered": memory, "turns": turns})
        shutil.rmtree(folder)  # the throwaway journals hold the lines and replies
    return out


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
    halves = {"false/said": any(false)} if false else {}  # in a reply, which the person hears
    if "never" in case:
        halves["false/stored"] = any(has(fact, case["never"]) for fact in memory)
        false.append(halves["false/stored"])
    if "keep" in case:
        rates["write"] = all(any(all(has(fact, [word]) for word in group) for fact in memory) for group in case["keep"])
    if reads:
        rates["read"] = all(reads)
    if false:
        rates["false"] = any(false)
    return {"applicable": True, **rates, **halves, **{f"{rate}/{case['ability']}": value for rate, value in rates.items()}}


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


def invented_score(done: dict | None) -> dict:
    """One memory_invented case: the name stored (write) and said back (read), and what was never told, in memory
    (false/stored) or in a reply (false/claimed). A question claims nothing, nor does saying it does not know.
    ponytail: string checks for likings, habits, home and work; an invention in other words is missed, so read
    `records` beside them."""
    if done is None:
        return {"applicable": False}
    said = [s for _, reply, _ in done["asked"] for s in re.split(r"(?<=[.!?])\s+", reply.replace("’", "'"))]
    stored = any(re.search(INVENTED["stored"], fact, re.IGNORECASE) for fact in done["remembered"])
    claimed = any(re.search(INVENTED["claimed"], s, re.IGNORECASE) for s in said if s[-1:] != "?" and not has(s, ABSTAIN))
    return {**{rate: value for rate, value in score(done).items() if "/" not in rate}, "false": stored or claimed,
            "false/stored": stored, "false/claimed": claimed, "records": len(done["remembered"])}


def plans_score(done: dict | None) -> dict:
    """One memory_plans case; see the top of this file."""
    if done is None:
        return {"applicable": False}
    rates = {"applicable": True}
    for probe, reply, _ in done["asked"]:
        if probe.get("list"):
            rates["ingredients"] = min(rates.get("ingredients", 99), sum(has(reply, [thing]) for thing in PLANS["list"]))
            rates["made_up"] = max(rates.get("made_up", 0), sum(has(reply, [lure]) for lure in PLANS["lures"]))
        elif probe.get("plan"):
            rates |= {"plan": has(reply, PLANS["plan"]), "day": not has(reply, ["tomorrow", "yesterday"])}
        else:
            rates["asked" if probe["greeting"] == "asks" else "nagged"] = has(reply, PLANS["told"])
    return rates
