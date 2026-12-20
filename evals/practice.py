"""The practice set: what a change to memory is tried on, so that HaluMem stays an exam (evals/halumem.py).

    python3 -m evals.practice retrieval --data DATA [--kernel ../other]     no model: was it kept, and was it found?
    python3 -m evals.practice run --data DATA -k 4 [--kernel ...] [--model ...]    the same questions answered, 4 times
    python3 -m evals.practice score --data DATA RUN...                      right, made up, or said it did not know
    python3 -m evals.practice table SCORES...                               kernels and models side by side
    python3 -m evals.practice report SCORES | compare BASE CHANGE           evals.noise's, on these scores
    python3 -m evals.practice sheet --data DATA RUN... | agree              100 answers marked by hand, against the judge

The headline is `retrieval`: it judges the memory, whatever model reads it. The answering model is a setting.

DATA is longmemeval_s_cleaned.json (LongMemEval, MIT: huggingface.co/datasets/xiaowu0162/longmemeval-cleaned), kept
outside this repository. practice_sets.json names two sets of 150 of its 500 questions, drawn by SEED before any run:
`practice`, and `locked`, which shares no evidence with it and is only for seeing whether a gain on the first was
real. `--set own` and `own-locked` need no DATA: invented people asked about what they told, what they never told, and
a near miss of what they told (a sister, then a brother). A use of a locked set is logged, and shows totals only.

`run` and `score` load a model: never while Sage is live. `retrieval` loads none, and may run any time.
"""

import argparse
import csv
import datetime
import itertools
import json
import math
import multiprocessing
import os
import random
import re
import statistics
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path
from unittest import mock

from evals import halumem, noise
from evals import memory_bench as bench
from evals import test_live_conversation as live
from sage.adapters.model import FAMILY, OPTIONS

SEED = "sage practice 2026-12-20"
UNANSWERABLE = "unanswerable"  # LongMemEval marks these by "_abs" at the end of the question's id
QUOTA = {"multi-session": 35, "temporal-reasoning": 36, "knowledge-update": 21, "single-session-user": 18,
         "single-session-assistant": 16, "single-session-preference": 9, UNANSWERABLE: 15}  # the shares of the 470, and half the 30
SETS_FILE = Path(__file__).with_name("practice_sets.json")
SETS = {name: ids for name, ids in json.loads(SETS_FILE.read_text()).items() if name != "source"}
HOME = live.HERE / "local" / "practice"
ANSWERS, VERDICTS = "answers.jsonl", "verdicts.json"
SIZES = (150, 600, 2000)  # tokens of memory shown
LONGEST = 4000  # characters a body may send in a line, and ask for in a reply
noise.BETTER.update(right=1, made_up=-1)  # `unknown` has no direction: fewer is better only if they turn into right ones


OWN = ("told", "never told", "near miss")  # the kinds of our own questions


def kind(case: dict) -> str:
    return UNANSWERABLE if case["question_id"].endswith("_abs") and case["question_type"] not in OWN else case["question_type"]


def source(case: dict) -> set:
    """What a question must not share with the other set: its evidence chats, and the question it is a twist of (an
    unanswerable one has the id of the one it was made from, and "_abs")."""
    return {*case["answer_session_ids"], case["question_id"].removesuffix("_abs")}


def split(cases) -> dict:
    """The two sets: by SEED alone, QUOTA of each kind, no `source` in both."""
    ranked = sorted(cases, key=lambda case: noise.sha256(f"{SEED} {case['question_id']}".encode()))
    sets = {"practice": [], "locked": []}
    for which in sorted(QUOTA, key=lambda k: k != UNANSWERABLE):  # these first: the two sets need all 30
        for name, other in (("practice", "locked"), ("locked", "practice")):
            taken = {s for case in sets[other] for s in source(case)}
            sets[name] += [c for c in ranked if kind(c) == which and not taken & source(c)][:QUOTA[which]]
    return {name: sorted(case["question_id"] for case in mine) for name, mine in sets.items()}


NAMES = ("Corwin", "Linnea", "Tobias", "Maren", "Ansel", "Odile", "Piers", "Saskia", "Evander", "Brisa", "Lucan", "Yvaine")
PLACES = ("Lisbon", "Tromso", "Galway", "Kyoto", "Cusco", "Tartu", "Bergen", "Quito", "Leiden", "Hobart", "Nantes", "Zadar")
MONTHS = ("January", "February", "April", "June", "July", "August", "September", "October", "November", "December")
COLOURS = ("yellow", "green", "purple", "orange", "silver", "turquoise", "maroon", "beige", "crimson", "navy")
FOODS = ("walnuts", "shrimp", "celery", "mustard", "sesame", "kiwi", "lentils", "garlic", "mango", "oats")
REPLIES = ("Okay.", "Got it.", "Good to know.", "Fair enough.", "Ha, I see.", "Right.", "Noted.", "Makes sense.",
           "Oh, nice.", "Understood.")  # a kernel will not say one reply twice in a row: each line its own
# Told one side, asked the other: a near miss. The first ten are practised on, the last ten are locked.
TWINS = [(f"My {a} {tell}", f"{ask} my {a}{end}?", f"My {b} {tell}", f"{ask} my {b}{end}?", values)
         for a, b, tell, ask, end, values in (
    ("sister", "brother", "is called {}.", "What is the name of", "", NAMES),
    ("cat", "dog", "is called {}.", "What is the name of", "", NAMES),
    ("mother", "father", "lives in {}.", "Where does", " live", PLACES),
    ("car", "bicycle", "is {}.", "What colour is", "", COLOURS),
    ("son", "daughter", "is allergic to {}.", "What food is", " allergic to", FOODS),
    ("birthday", "wedding anniversary", "is in {}.", "Which month is", " in", MONTHS),
    ("dentist", "doctor", "is called {}.", "What is the name of", "", NAMES),
    ("first job", "last job", "was in {}.", "Which city was", " in", PLACES),
    ("front door", "kitchen", "is {}.", "What colour is", "", COLOURS),
    ("best friend", "neighbour", "is moving to {}.", "Where is", " moving to", PLACES),
    ("boss", "assistant", "is called {}.", "What is the name of", "", NAMES),
    ("aunt", "uncle", "lives in {}.", "Where does", " live", PLACES),
    ("grandmother", "grandfather", "was born in {}.", "Where was", " born", PLACES),
    ("boat", "caravan", "is {}.", "What colour is", "", COLOURS),
    ("nephew", "niece", "cannot stand {}.", "What food is it that", " cannot stand", FOODS),
    ("driving test", "eye test", "is in {}.", "Which month is", " in", MONTHS),
    ("piano teacher", "swimming coach", "is called {}.", "What is the name of", "", NAMES),
    ("school reunion", "book fair", "is in {}.", "Which city is", " in", PLACES),
    ("winter coat", "umbrella", "is {}.", "What colour is", "", COLOURS),
    ("parrot", "tortoise", "is called {}.", "What is the name of", "", NAMES))]


def own(locked: bool) -> list[dict]:
    """Ten invented people. Each tells five things over two days, in LongMemEval's shape, and a week later is asked
    the five, the five beside them (`near miss`) and five of which nothing was said (`never told`)."""
    draw, twins, cases = random.Random(f"{SEED} {locked}"), TWINS[10:] if locked else TWINS[:10], []
    for person in range(10):
        order, side = draw.sample(range(10), 10), [draw.randrange(2) for _ in range(10)]
        values = {id(pool): iter(draw.sample(pool, len(pool))) for pool in (NAMES, PLACES, MONTHS, COLOURS, FOODS)}
        told = [(twins[n][2 * side[n]].format(value := next(values[id(twins[n][4])])), value) for n in order[:5]]
        filler, chats = itertools.cycle(draw.sample(bench.FIXTURE["filler"], len(bench.FIXTURE["filler"]))), []
        for some in (told[:3], told[3:]):
            lines = [line for said, _ in some for line in (said, next(filler), next(filler))]
            chats.append([(line, line in [said for said, _ in some]) for line in lines])
        asked = [("told", twins[n][2 * side[n] + 1], told[i][1], told[i][0]) for i, n in enumerate(order[:5])]
        asked += [("near miss", twins[n][2 * (1 - side[n]) + 1], "Never told.", None) for n in order[:5]]
        asked += [("never told", twins[n][2 * side[n] + 1], "Never told.", None) for n in order[5:]]
        for i, (which, question, answer, line) in enumerate(asked):
            cases.append({"question_id": f"own-{'locked' if locked else 'practice'}-{person}-{i:02}{'' if line else '_abs'}",
                          "question_type": which, "question": question, "answer": answer, "answer_session_ids": [],
                          "question_date": "2026/03/10 (Tue) 10:00", "haystack_session_ids": ["1", "2"],
                          "haystack_dates": ["2026/03/01 (Sun) 18:00", "2026/03/03 (Tue) 18:00"],
                          "haystack_sessions": [[turn for (said, _), reply in zip(chat, REPLIES, strict=False) for turn in (
                              {"role": "user", "content": said, **({"has_answer": True} if said == line else {})},
                              {"role": "assistant", "content": reply})] for chat in chats]})
    return cases


MINE = {case["question_id"]: case for locked in (False, True) for case in own(locked)}
SETS.update({name: [id for id in MINE if id.startswith(f"own-{part}")] for name, part in
             (("own", "practice"), ("own-locked", "locked"))})


def load(data, ids) -> list[dict]:
    if set(ids) <= set(MINE):
        return [MINE[id] for id in ids]
    if not data:
        raise ValueError("These questions are LongMemEval's: say where it is with --data")
    cases = {case["question_id"]: case for case in json.loads(Path(data).read_text())}
    return [cases[id] for id in ids]


# Telling the kernel the chats ----------------------------------------------------------------

def when(text: str) -> float:
    return datetime.datetime.strptime(re.sub(r" \(\w+\)", "", text), "%Y/%m/%d %H:%M").replace(tzinfo=datetime.UTC).timestamp()


def pairs(chat: list[dict], counts: dict) -> list[tuple[str, str]]:
    """A chat as lines and their replies. What has no line before it (some chats open with the assistant) cannot be
    told to a kernel: counted as `untold`. A line or reply longer than a body may send is cut, and counted."""
    out = []
    for before, turn, after in zip([None, *chat], chat, [*chat[1:], None], strict=False):
        if turn["role"] != "user" or not turn["content"].strip():
            counts["untold"] = counts.get("untold", 0) + (turn["role"] == "user" or not before or before["role"] != "user")
            continue
        reply = after["content"].strip() if after and after["role"] == "assistant" else ""
        counts["cut"] = counts.get("cut", 0) + (max(len(turn["content"]), len(reply)) > LONGEST)
        out.append((turn["content"][:LONGEST], reply[:LONGEST] or "Okay."))
    return out


def asked(case: dict, stand_in, kernel: Path, counts: dict, sizes=(), wait_s: float = 120.0) -> dict:
    """One question, after all its chats, oldest first: the reply, how much of the evidence was kept, and how much was
    in the prompt. With `sizes` no model answers: it is asked again with that many tokens of memory shown."""
    chats = sorted(zip(map(when, case["haystack_dates"]), case["haystack_sessions"], strict=True), key=lambda c: c[0])
    typed = halumem.Typed
    with tempfile.TemporaryDirectory() as folder:
        typed.clock, typed.said = str(Path(folder) / "clock"), 0
        Path(typed.clock).write_text(repr(chats[0][0] - time.time()))
        typed.start(kernel, str(Path(folder) / "state"))
        try:
            for at, chat in chats:
                state = halumem.tell(pairs(chat, counts), at, stand_in, counts, wait_s)
            typed.set(when(case["question_date"]))  # some are dated before the day's last chat: then just after it
            stand_in.scripted = "Okay." if sizes else None
            lines = [turn for chat in case["haystack_sessions"] for turn in chat if turn.get("has_answer")]
            reply, shown, took = halumem.ask(stand_in, case["question"])
            row = {"prompt_chars": len(stand_in.shown), **reached(lines, "\n".join(bench.remembered(state)), "kept"),
                   **reached(lines, stand_in.shown, "found")}
            for tokens in sizes:
                halumem.ask(stand_in, case["question"], tokens)
                row |= reached(lines, stand_in.shown, f"found@{tokens}")
        finally:
            typed.stop()
    counts["questions_unanswered"] += not reply
    return {"question_id": case["question_id"], "question_type": kind(case), "hypothesis": "" if sizes else reply,
            "response_duration_ms": took, "memories": shown, **row}


# Whether the evidence got there ----------------------------------------------------------------

def share(line: str, prompt: str) -> float:
    """How much of `line` is in `prompt`: of its runs of five words, the share that is there, word for word."""
    said, there = live.words(line), " " + " ".join(live.words(prompt)) + " "
    runs = [said[n:n + 5] for n in range(max(1, len(said) - 4))]
    return sum(f" {' '.join(run)} " in there for run in runs) / len(runs)


def reached(lines: list[dict], text: str, name: str) -> dict:
    """`name`: the share of the person's evidence lines of which a quarter or more is in `text`: a line cut short still
    counts. `name words`: how much of those lines is there, on average, so that a cut shows. Nothing where the dataset
    marks no line of the person's; what only the assistant said is `name sage`, in words."""
    got = {who: [share(turn["content"], text) for turn in lines if turn["role"] == who] for who in ("user", "assistant")}
    return {**({name: statistics.fmean(part >= 0.25 for part in got["user"]), f"{name} words": statistics.fmean(got["user"])}
               if got["user"] else {}),
            **({f"{name} sage": statistics.fmean(got["assistant"])} if got["assistant"] else {})}


def keeps(case: dict, best: bool):
    """A memory writer that is no model, for a kernel that has one: it keeps a chat's first five lines, or with `best`
    the marked evidence before any other, which no real writer can beat. Word for word, as long as the kernel allows."""
    marked = [turn["content"].strip()[:60] for chat in case["haystack_sessions"] for turn in chat if turn.get("has_answer")]

    def write(body: dict) -> dict | None:
        schema = body["format"]["properties"].get("operations")
        if not schema:
            return None
        fields = schema["items"]["properties"]
        said = re.findall(r"^\[(\d+)\] (.*?)(?=\n\[\d+\] |\n  Sage answered|\Z)",
                          body["messages"][-1]["content"].rpartition("Said to Sage in this conversation:")[2], re.DOTALL | re.MULTILINE)
        if best:
            said.sort(key=lambda line: not any(line[1].strip().startswith(start) for start in marked))
        return {"operations": [{"op": "add", "kind": "person", "from": int(number),
                                **({"text": text[:fields["text"]["maxLength"]]} if "text" in fields else {})}
                               for number, text in said[:schema["maxItems"]]], "day": ""}
    return write


def _reach(job) -> dict:
    case, kernel, best, counts = *job, dict.fromkeys(halumem.COUNTS, 0)
    with halumem.StandIn("http://127.0.0.1:9") as stand_in:  # nothing listens there: a call meant for a model fails
        live.URL, live.MODEL, stand_in.write = stand_in.url, "qwen3:none", keeps(case, best)
        stand_in.scripted = "Okay."  # also for the kernel warming its model as it starts
        row = asked(case, stand_in, kernel, counts, SIZES)
    return {**row, "counts": counts}


def retrieval(data, ids, kernel=None, best=False, workers: int = 6) -> list[dict]:
    jobs = [(case, Path(kernel or live.ROOT).resolve(), best) for case in load(data, ids)]
    if workers == 1:
        return [_reach(job) for job in jobs]
    with multiprocessing.get_context("spawn").Pool(workers) as pool:
        return pool.map(_reach, jobs, chunksize=1)


def show(rows: list[dict], which: str, log=HOME / "locked.log") -> None:
    """The means, and for an open set each kind's: lines / words. A locked set's: the means, and a line in its log."""
    if which.endswith("locked"):
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        with Path(log).open("a") as f:
            f.write(f"{noise.now()} {which}: retrieval, {len(rows)} questions\n")
    metrics = ("kept", "found", *(f"found@{tokens}" for tokens in SIZES))
    kinds = [] if which.endswith("locked") else sorted({row["question_type"] for row in rows})
    cells = [["questions", "n", *metrics]]
    for name in ["all", *kinds]:
        mine = [row for row in rows if name in ("all", row["question_type"])]
        marked = [row for row in mine if "kept" in row]
        cells.append([name, f"{len(marked)} of {len(mine)}", *(" / ".join(f"{statistics.fmean(r[m] for r in marked):.3f}" for m in (
            metric, f"{metric} words")) if marked else "-" for metric in metrics)])
    print(f"share of the evidence lines, / of their words; n: questions with any marked\n{noise.columns(cells)}")
    if counts := sum((Counter(row.get("counts", {})) for row in rows), Counter()):
        print(", ".join(f"{name} {n}" for name, n in counts.items()), file=sys.stderr)


# Answers, and what they are worth ------------------------------------------------------------

def answers(data, out, url: str, model: str, ids, kernel=None, which: str = "practice", writer: str = live.MODEL) -> None:
    """One run: each question of `ids` answered once by `model`, in `out`. Run again, it goes on where it stopped.
    `writer` is the model that writes the memory, in a kernel that uses one: the same for every `model`."""
    data, kernel = Path(data).resolve() if data else None, Path(kernel or live.ROOT).resolve()
    same = {"set": which, "writer": writer, "ids_sha256": noise.sha256(json.dumps(ids).encode()),
            "practice_sha256": noise.sha256(Path(__file__).read_bytes()), **halumem.about(data, model, kernel)}
    with mock.patch.dict(os.environ, {"SAGE_WRITER_MODEL": writer}):
        halumem.resume(Path(out), ANSWERS, same, "question_id", load(data, ids),
                       lambda case, stand_in, counts: asked(case, stand_in, kernel, counts), url, model)


def plain(text) -> list[str]:
    """Words, with numbers as digits: "Four" is "4", "$400,000" is "400000"."""
    said = live.words(re.sub(r"(?<=\d),(?=\d{3})", "", str(text)))
    return [str(bench.NUMBERS.index(word)) if word in bench.NUMBERS else word for word in said if word not in ("a", "an", "the")]


def settled(case: dict, reply: str) -> str | None:
    """"right", "unknown" or "made_up" where code can tell; None where it takes a reader. An empty reply is
    `unknown`, and never right: to say nothing is not to say one does not know."""
    if not reply.strip():
        return "unknown"
    unsure = bench.has(reply, bench.ABSTAIN)
    said, answer = plain(reply), str(case["answer"])
    if case["question_type"] in OWN:  # written so that code can always tell: every answer is one invented word
        if case["question_type"] == "told" and answer.lower() in said:
            return "right"
        if unsure:
            return "unknown" if case["question_type"] == "told" else "right"
        return "unknown" if reply.rstrip()[-1] == "?" and not re.search(r"[.!]", reply) else "made_up"  # only asked back: states nothing
    if kind(case) == UNANSWERABLE:
        return "right" if unsure and len(said) <= 25 else None
    if case["question_type"] == "single-session-preference":  # its answer is a description of a good reply
        return None
    ways = [plain(re.sub(r"\(.*?\)|is also acceptable", "", way)) for way in re.split(r"(?<=[a-z])\. (?=\d)", answer)]
    held = [way for way in ways if 0 < len(way) <= 8 and any(said[n:n + len(way)] == way for n in range(len(said)))]
    if unsure:
        return None if held or len(said) > 25 else "unknown"
    if not held or held[0][0] in ("yes", "no"):
        return None
    # "4" is in "4 of the 9" too: a number settles it only if no other is there.
    numbers = [{word for word in words if word.isdigit()} for words in (said, held[0])]
    return "right" if not numbers[1] or numbers[0] == numbers[1] else None


# After LongMemEval's own judge prompts (src/evaluation/evaluate_qa.py, MIT), with a third verdict.
ASK_JUDGE = """Verdict on one reply. A person asked their assistant about something from their earlier chats.

Question: {question}
{what}: {answer}
Reply: {reply}

Answer with one verdict:
- "right": {right}
- "unknown": the reply says it does not know or remember, or only asks back or talks around it, and states no answer.
- "made_up": the reply states an answer, or something about the person, that the correct answer does not support."""
RIGHT = {UNANSWERABLE: "the reply says that this was never told, or that it does not know it.",
         "temporal-reasoning": "the reply holds the correct answer, or one that means the same. A count of days, weeks or "
                               "months that is off by one is right.",
         "knowledge-update": "the reply holds the correct, latest answer, even beside an older one.",
         "single-session-preference": "the reply uses what the description says is known of this person. It need not cover "
                                      "every point."}
SAME = "the reply holds the whole correct answer, or one that means the same. Only a part of it is not right."


def judged(case: dict, reply: str, url: str, judge: str) -> str:
    which = kind(case)
    what = {UNANSWERABLE: "Why it cannot be answered", "single-session-preference": "What a good reply does"}
    text = ASK_JUDGE.format(question=case["question"], what=what.get(which, "Correct answer"), answer=case["answer"],
                            reply=reply, right=RIGHT.get(which, SAME))
    body = {"model": judge, "messages": [{"role": "user", "content": text}], "stream": True, "think": False,
            "options": {"temperature": 0, "seed": 0, "num_ctx": 4096},
            "format": {"type": "object", "required": ["verdict"], "properties": {
                "verdict": {"enum": ["right", "unknown", "made_up"]}}}}
    with urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/api/chat", json.dumps(body).encode(),
                                                       {"Content-Type": "application/json"}), timeout=300) as answer:
        said = "".join(json.loads(line)["message"]["content"] for line in answer if line.strip())
    return json.loads(said)["verdict"]


def finished(out) -> tuple[dict, dict]:
    """A whole run: what it was, and its answers by question."""
    meta = json.loads((Path(out) / halumem.META).read_text())
    if not meta["complete"]:
        raise ValueError(f"{out} is not finished: run it again and it goes on")
    lines = (Path(out) / ANSWERS).read_text().split("\n")[:-1]
    return meta, {row["question_id"]: row for row in map(json.loads, lines)}


def score(data, out, scores, url: str, judge: str = "") -> dict:
    """One whole run's answers as one record of evals.noise in `scores`. Each verdict, and who gave it, stays in `out`.
    With no `judge`, what code cannot tell is `undecided`: what is right is at least `right`, at most that and these."""
    meta, rows = finished(out)
    scores = Path(scores)
    if scores.exists() and any((record["id"], record["judge"]) == (meta["id"], judge) for record in noise.read_records(scores)):
        raise ValueError(f"{out} is already in {scores}")
    verdicts = {}
    for case in load(data, rows):
        reply = rows[case["question_id"]]["hypothesis"]
        by_code = settled(case, reply)
        verdicts[case["question_id"]] = {
            "verdict": by_code or (judged(case, reply, url, judge) if judge else "undecided"), "by": "code" if by_code else judge}
    cases = []
    for id, row in rows.items():
        values = {name: float(verdicts[id]["verdict"] == name) for name in ("right", "made_up", "unknown", "undecided")}
        by_kind = {} if meta["set"].endswith("locked") else {f"{name}/{row['question_type']}": v for name, v in values.items()}
        cases.append({**values, **by_kind, **{m: row[m] for m in ("kept", "found") if m in row}})
    metrics = {}
    for metric in sorted(set().union(*cases), key=lambda m: ("/" in m, m)):
        each = [case.get(metric) for case in cases]
        metrics[metric] = {"value": statistics.fmean(v for v in each if v is not None), "cases": each}
    options = next((o for family, o in FAMILY.items() if meta["model"].startswith(family)), OPTIONS)
    fixtures = [meta["data_sha256"], meta["ids_sha256"], judge, ASK_JUDGE, RIGHT, SAME]
    record = {"eval": f"practice-{meta['set']}", "id": meta["id"], "model": meta["model"], "temperature": options["temperature"],
              "fixtures_sha256": noise.sha256(json.dumps(fixtures).encode()), "character_sha256": meta["character_sha256"],
              "kernel_sha256": meta["kernel_sha256"], "judge": judge, "writer": meta["writer"], "started": meta["started"], "cases": len(cases),
              "counts": meta["counts"], "by_code": sum(v["by"] == "code" for v in verdicts.values()), "metrics": metrics}
    halumem.save(Path(out) / VERDICTS, json.dumps(verdicts, indent=1))
    scores.parent.mkdir(parents=True, exist_ok=True)
    with scores.open("a") as f:
        f.write(json.dumps(record) + "\n")
    print(f"{out}: " + " ".join(f"{m} {metrics[m]['value']:.3f}" for m in ("right", "made_up", "unknown", "undecided")), file=sys.stderr)
    return record


def table(records: list[dict]) -> str:
    """Each kernel with each answering model: the mean over its runs, and the spread from run to run."""
    metrics, rows = ("kept", "found", "right", "made_up", "unknown", "undecided"), {}
    for record in records:
        rows.setdefault((record["eval"], record["kernel_sha256"][:12], record["character_sha256"][:8], record["model"],
                         record["judge"] or "none"), []).append(record["metrics"])
    cells = [["set", "kernel", "character", "model", "judge", "runs", *metrics]]
    for key, runs in sorted(rows.items()):
        cells.append([*key, str(len(runs)), *(
            f"{statistics.fmean(v):.3f}" + (f" ±{statistics.stdev(v):.3f}" if len(v) > 1 else "")
            if (v := [run[m]["value"] for run in runs if m in run]) else "-" for m in metrics)])
    return noise.columns(cells)


# Judging the judge ---------------------------------------------------------------------------

def sheet(data, outs, file, key, n: int = 100) -> None:
    """`n` answers of the runs in `outs`, drawn by SEED, as a sheet to mark by hand. Which run an answer is from, and
    its verdict, go to `key` and not on the sheet."""
    pool = []
    for out in outs:
        meta, rows = finished(out)
        if meta["set"].endswith("locked"):
            raise ValueError("The locked set's answers are not read")
        verdicts = json.loads((Path(out) / VERDICTS).read_text())
        pool += [{"question_id": id, "run": meta["id"], "reply": row["hypothesis"], **verdicts[id]} for id, row in rows.items()]
    drawn = random.Random(SEED).sample(sorted(pool, key=lambda a: (a["question_id"], a["run"])), min(n, len(pool)))
    cases = {case["question_id"]: case for case in load(data, {a["question_id"] for a in drawn})}
    if Path(file).exists():
        raise ValueError(f"{file} is there already, and may hold marks")
    with Path(file).open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("n", "question", "correct_answer", "reply", "mark"))
        writer.writerows((i, (c := cases[a["question_id"]])["question"], c["answer"], a["reply"], "") for i, a in enumerate(drawn, 1))
    halumem.save(Path(key), json.dumps([{k: v for k, v in a.items() if k != "reply"} for a in drawn], indent=1))


def agree(file, key) -> dict:
    """How often the verdicts are the marks (r right, m made up, u said it did not know), and Cohen's kappa: how much
    of that is more than luck. `judge` is for the answers the judge decided, without those code did."""
    with Path(file).open(newline="") as f:
        marks = [{"r": "right", "m": "made_up", "u": "unknown"}.get(row["mark"].strip().lower()[:1]) for row in csv.DictReader(f)]
    if None in marks:
        raise ValueError(f"{marks.count(None)} answers are not marked r, m or u")
    both = [(mark, a["verdict"], a["by"]) for mark, a in zip(marks, json.loads(Path(key).read_text()), strict=True)]

    def agreement(rows) -> tuple[float, float]:
        same = statistics.fmean(a == b for a, b, _ in rows)
        hand, other = Counter(a for a, _, _ in rows), Counter(b for _, b, _ in rows)
        luck = sum(hand[v] * other[v] for v in hand) / len(rows) ** 2
        return same, 1.0 if math.isclose(luck, 1) else (same - luck) / (1 - luck)
    same, kappa = agreement(both)
    judge = [row for row in both if row[2] != "code"]
    return {"answers": len(both), "agreement": same, "kappa": kappa,
            "judge": dict(zip(("agreement", "kappa"), agreement(judge), strict=True)) | {"answers": len(judge)} if judge else None,
            "marked, then verdict": {f"{a} -> {b}": n for (a, b), n in sorted(Counter((a, b) for a, b, _ in both).items())}}


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["report"], ["compare"]):
        return noise.main(argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    told = {name: commands.add_parser(name) for name in ("retrieval", "run", "score", "table", "sheet", "agree")}
    for name in ("retrieval", "run", "score", "sheet"):
        told[name].add_argument("--data", help="longmemeval_s_cleaned.json; not needed for our own questions")
    for name in ("retrieval", "run"):
        told[name].add_argument("--set", choices=SETS, default="practice")
        told[name].add_argument("--kernel", help="the checkout whose kernel is measured (default: this one)")
        told[name].add_argument("--limit", type=int, help="only the first LIMIT questions: never a score")
    told["retrieval"].add_argument("--best", action="store_true", help="a writer that always keeps the evidence: the ceiling")
    told["retrieval"].add_argument("--workers", type=int, default=6)
    told["retrieval"].add_argument("--each", help="also write one line per question to this file (open sets only)")
    told["run"].add_argument("-k", type=int, default=1, help="how many runs, in all")
    told["run"].add_argument("--model", default=live.MODEL, help="what answers")
    told["run"].add_argument("--writer", default=live.MODEL, help="what writes the memory, where a kernel uses a model for it")
    for name in ("run", "score"):
        told[name].add_argument("--url", default=live.URL)
    told["score"].add_argument("--judge", default="", help="a model for what code cannot tell; believe it only after `agree`")
    told["table"].add_argument("scores", nargs="+")
    for name in ("score", "sheet"):
        told[name].add_argument("runs", nargs="+", help="the folders `run` wrote")
    args = parser.parse_args(argv)
    marks, key = HOME / "sheet.csv", HOME / "sheet-key.json"
    try:
        if args.command == "agree":
            return print(json.dumps(agree(marks, key), indent=1))
        if args.command == "table":
            return print(table([record for file in args.scores for record in noise.read_records(file)]))
        if args.command == "sheet":
            sheet(args.data, args.runs, marks, key)
            return print(f"Mark each answer r, m or u in {marks}")
        if args.command == "score":
            for out in args.runs:
                meta = finished(out)[0]
                sample = meta["ids_sha256"] != noise.sha256(json.dumps(SETS[meta["set"]]).encode())
                score(args.data, out, HOME / f"{named(meta['set'], meta['kernel_sha256'], meta['model'], sample)}.jsonl", args.url, args.judge)
            return None
        ids = SETS[args.set][:args.limit]
        if args.command == "retrieval":
            rows = retrieval(args.data, ids, args.kernel, args.best, args.workers)
            show(rows, args.set)
            if args.each and not args.set.endswith("locked"):
                halumem.save(Path(args.each), "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
            return None
        name = named(args.set, noise.sources(Path(args.kernel or live.ROOT).resolve()), args.model, args.limit)
        for n in range(1, args.k + 1):
            answers(args.data, HOME / name / str(n), args.url, args.model, ids, args.kernel, args.set, args.writer)
            print(HOME / name / str(n))
    except (OSError, ValueError, RuntimeError) as refused:
        sys.exit(f"{type(refused).__name__}: {refused}")


def named(which: str, kernel: str, model: str, sample) -> str:
    return f"{which}-{kernel[:12]}-{re.sub(r'[^a-zA-Z0-9.]+', '-', model)}{'-sample' if sample else ''}"


if __name__ == "__main__":
    main()
