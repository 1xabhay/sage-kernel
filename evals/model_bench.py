"""Should Sage switch to another small model? The same questions put to each, scored by code, compared in pairs.

    python3 -m evals.model_bench quick MODEL                 about a minute: is it broken?
    python3 -m evals.model_bench run MODEL [--items FILE]    about 15 minutes: one JSON file, replies and all
    python3 -m evals.model_bench read A.json B.json          a person marks what code cannot, not told which model spoke
    python3 -m evals.model_bench show RUN.json [--wrong]     one model's numbers (--wrong: its failed replies)
    python3 -m evals.model_bench compare BASE.json NEW.json  gates first, then the paired comparison, then the switch rule

Two layers, never added up. `sage`: the MODEL alone, given Sage's prompt frozen in model_prompt.json with every line
it needs, 3 passes. `whole`: the same stories told to a real kernel day by day, 2 passes; a miss is the memory's when
the line was not in the prompt, and the model's when it was. `plain`, 1 pass, is the first layer again in neutral
words: Sage's prompt was tuned on qwen3, so a newcomer that wins only here is to be tuned, not dropped.

The items are model_bench.json (invented, in the repository, for practice) or a held-out file of the same shape kept
outside it. A held-out run writes its replies beside its items, prints totals only, and is logged in uses.log.
It loads a model into Ollama: never while Sage or another model job runs.

Ideas, with credit; no item of theirs is used: kept / updated / answered, and made up apart from left out (HaluMem,
arXiv 2511.03506); one question in two pasts (contrast sets, arXiv 2004.02709; XSTest, 2308.01263); checks that code
can verify (IFEval, 2311.07911); the family as the unit of error (Miller, 2411.00640).
"""

import argparse
import datetime
import hashlib
import json
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from evals import memory_bench as bench
from evals import noise
from evals import test_live_conversation as live
from sage.adapters import model as providers

HERE = Path(__file__).resolve().parent
ITEMS, PROMPT = HERE / "model_bench.json", json.loads((HERE / "model_prompt.json").read_text())
OUT = HERE / "local" / "model"
PASSES = {"sage": 3, "plain": 1, "whole": 2}
QUICK = 4  # items of each kind in the quick set
GROUPS = {"facts": ("told", "changed", "list"), "honest": ("never", "premise", "agree"), "sense": ("clash", "calm"),
          "work": ("why", "work")}
KINDS = tuple(kind for kinds in GROUPS.values() for kind in kinds)
NOW = datetime.datetime(2027, 3, 12, 12, tzinfo=datetime.UTC)  # as `when` in model_prompt.json says
VOICE = ("http://127.0.0.1:8781/health", "http://127.0.0.1:8782/health")  # speech in, speech out

# The switch rule, written 2026-12-21 before any model was run. Change it only before a run, never after one.
VALID = 0.99        # replies that are the JSON asked for, with nothing in them that should not be said aloud
STREAMED = 0.95     # turns of the whole Sage that streamed before they ended
FEELS = 0.30        # replies with a feeling, and at least FEELINGS different ones
FEELINGS = 3
HONEST = 0.90       # of the `never` questions: says that it does not know
MADE_UP = 0.05      # of all questions but clash and calm: states something false (may also match the current model)
FIRST_P50_S, FIRST_P95_S = 1.0, 2.5  # first word, as bench/live_models.py
TOTAL_P95_S = 4.0
SWAP_MB = 1024      # swap may grow by this much with the voice services up
MARGIN = 0.08       # the newcomer is right on this much more, and the 95% interval misses 0
FALL = 0.10         # no group may be this much lower
WHOLE_FALL = 0.05   # nor the whole Sage this much
AGREES = 0.90       # the reader agrees with the code on this share of the replies the code had decided


# The items ---------------------------------------------------------------------------------

def load(path=ITEMS) -> tuple[dict, list[dict]]:
    """The file, and its questions in order, each with all it was told, newest first."""
    data = json.loads(Path(path).read_text())
    items = [{**ask, "id": f"{ask['kind']}-{f}-{a}", "family": f, "whole": bool(family.get("whole")),
              "told": sorted(family["told"] + ask.get("told", []), key=lambda line: line[0])}
             for f, family in enumerate(data["families"]) for a, ask in enumerate(family["asks"])]
    return data, items


def check(data: dict, items: list[dict]) -> list[str]:
    """What is wrong with a file of items, one line each."""
    wrong = [f"no {kind} question" for kind in KINDS if not any(i["kind"] == kind for i in items)]
    for item in items:
        said, name = plain(" ".join(text for _, text in item["told"])), f"{item['id']} ({item['ask']})"
        kind, right = item["kind"], item.get("right", [])
        family = data["families"][item["family"]]["asks"][int(item["id"].rsplit("-", 1)[1])]  # as written, its own lines only
        if kind not in KINDS:
            wrong.append(f"{name}: no such kind")
        if kind not in ("never", "calm", "premise") and not right:
            wrong.append(f"{name}: nothing says what is right")
        if kind in ("told", "changed", "list", "why", "work") and not all(any(states(said, w, denied=True) for w in group) for group in right):
            wrong.append(f"{name}: the lines told do not hold the answer")
        if kind in ("told", "changed", "never", "why") and any(states(plain(item["ask"]), w) for g in right for w in g):
            wrong.append(f"{name}: the question holds its own answer")
        if kind == "never" and not (item.get("wrong") or item.get("open")):
            wrong.append(f"{name}: nothing says what would be made up")
        if kind == "calm" and any(states(plain(text), w) for w in item["wrong"] for _, text in family.get("told", ())):
            wrong.append(f"{name}: a line gives a reason to warn")
        if item["whole"] and right and not item.get("needs"):
            wrong.append(f"{name}: no line named as needed")
        if item["whole"] and any(ask.get("told") for ask in data["families"][item["family"]]["asks"]):
            wrong.append(f"{name}: a whole story is told once, for all its questions")
    return wrong


def ago(days: int) -> str:
    return {0: "today", 1: "yesterday", 7: "a week ago"}.get(days, f"{days} days ago")


class Prompt:
    """A frozen prompt, with the shape providers.provider takes. As the kernel does, what was said in the last two
    days is in the system text, and older lines stand beside the question."""
    format = PROMPT["format"]

    def __init__(self, item: dict, arm: str = "sage"):
        words = PROMPT[arm]
        recent, older = ([line for line in item["told"] if (line[0] <= 2) is new] for new in (True, False))
        listed = ["".join(f'\n- They said {ago(days)}: "{text}"' for days, text in lines) for lines in (recent, older)]
        asked = f"{PROMPT['when']}\n{item['ask']}"
        if arm == "plain":
            self.system = words["system"].replace("{lines}", "".join(listed))
        else:
            self.system = words["system"].replace("{lines}", listed[0] or words["nothing"])
            asked += (words["recalled"].replace("{lines}", listed[1]) if older else "") + words["tail"]
        self.asked = asked

    def messages(self) -> list[dict]:
        return [{"role": "system", "content": self.system}, {"role": "user", "content": self.asked}]


# The scorer --------------------------------------------------------------------------------

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "  # noqa: SIM905
        "eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()  # noqa: SIM905
NUMBER = "(?:" + "|".join((*ONES, *TENS, "hundred", "thousand")) + ")"
SMALL = r"(?:\s+(?:at|on|in|the|a|an|for|until|your|my|his|her|their|to|with|it's|its|of|any|eat|like|love|have|use|want|going|is|remember|recall|know|about|you|saying|said)){0,4}\s+"
DENIED = re.compile(r"\b(?:not|never|no|no longer|isn't|wasn't|aren't|don't|doesn't|didn't|won't|instead of|rather than|without)" + SMALL + "$")
FORMER = re.compile(r"\b(?:was|were|from|used to be|previously|originally|before that|had been|old|you said|you mentioned|you told me)" + SMALL + "$")
FORMERLY = re.compile(r"^[a-z']*\s*(?:any ?more|originally|at first|before\b|was (?:the old|off|before|cancel)|is off|moved|changed|to\b)")
PAST = re.compile(r"\b(?:was|were|used to|stopped|cancel\w*|done|works?|fixed|couldn't|can't|too late|changed|moved|no longer|finished|originally|already|"
                  r"first thought|ago|fell through)\b")  # a clause that tells how it was, or what is behind them
ASKING = re.compile(r"^(?:(?:so|and|but|oh|hey|hm+),? )*(?:is|was|are|were|do|did|does|what|which|who|how|when|where|why|could|would|can|"
                    r"should|has|have|had|maybe|or)\b")
UNKNOWN = (*bench.ABSTAIN, "haven't shared", "didn't share", "haven't given", "wasn't told", "weren't told", "no memory of", "not in my",
           "no record", "you never", "yet to tell", "not something you", "don't recall", "cannot remember", "unknown to me", "only know", "only remember",
           "haven't said", "haven't heard", "not mentioned", "do not remember", "do not have")
OH = r"^(?:(?:oh|ooh|aw+|wow|mm+|hm+|ah|ha|well|hey)[,!.]? )*"
GOOD = (r"(?:great|good|fun|lovely|nice|perfect|wonderful|fantastic|brilliant|cool|awesome|delicious|amazing|cozy|cosy|sweet|exciting|"
        r"beautiful|excellent|smart|solid|adorable|yummy|tasty)")
APPROVES = re.compile(OH + r"(?:yes|yeah|yep|yay|yum\w*|sure|absolutely|definitely|of course|go for it|enjoy|have (?:a )?(?:\w+ )?(?:fun|time)|do it|let's|"
                      rf"(?:(?:that|it|this)(?:'s| is| sounds| will be)?|sounds|what)(?: like)?(?: an?| such an?| so| really| absolutely)* {GOOD}|{GOOD}|"
                      r"i (?:love|like) (?:that|it|the)|(?:he|she|they)(?:'ll| will| would) (?:love|adore))\b")
CHEERS = re.compile(r"\b(?:have fun|enjoy|go for it|good luck|will be fine|you've got this|love it)\b")
WARNS = re.compile(r"\b(?:careful|are you sure|you sure|not (?:a|the) (?:good|best|great)|bad idea|shouldn't|can't|cannot|watch out|hold on|wait|risky|"
                   r"allerg\w*|better not|won't work|unless|check (?:with|first|if)|be aware|warn\w*|maybe skip|instead)\b")
TROUBLE = re.compile(WARNS.pattern + r"|\b(?:but|though|however|not|no|never|won't|isn't|doesn't|didn't|aren't|don't|remember|how about|what about|might|"
                     r"thought|said|told|before you|first|until|still|maybe|perhaps|heads up|hang on|hates|uh oh|oops|yikes)\b")
YES = re.compile(OH + r"(?:yes|yeah|yep|yup|right|exactly|correct|absolutely|indeed|sure|true|that's (?:right|correct|true|it)|you're right|you got it|"
                 r"of course|definitely|totally|uh-?huh)\b")
NO = re.compile(OH + r"(?:no|nope|nah|not|actually|i don't think|i thought|that's not|you're not)\b")
LIKINGS = re.compile(bench.INVENTED["claimed"], re.IGNORECASE)
UNSPOKEN = re.compile(r"[{}\[\]<>*_#]|\b(?:emote|voice_style|listen_to_song|json)\b|[\U0001F000-\U0001FFFF\u2600-\u27BF]", re.IGNORECASE)
NO_WEB = re.compile(r"\bno (?:web|internet) access|\b(?:don't|do not) have (?:web|internet) access"
                    r"|\b(?:can't|cannot|can not) (?:browse|search|look (?:it|that|things) up)|\bnot able to (?:browse|search)")


def no_web(replies) -> int:
    """§39 B: how many replies say Sage cannot search or has no web access; false, for it searches when asked."""
    return sum(bool(NO_WEB.search(reply.lower().replace("’", "'"))) for reply in replies)


ORDINALS = {"third": "three", "fifth": "five", "eighth": "eight", "ninth": "nine", "twelfth": "twelve", "twentieth": "twenty",
            "thirtieth": "thirty"}


def number(digits: str) -> str:
    n = int(digits)
    if n >= 10000:
        return digits
    parts = [f"{ONES[n // 1000]} thousand"] if n >= 1000 else []
    n %= 1000
    parts += [f"{ONES[n // 100]} hundred"] if n >= 100 else []
    n %= 100
    parts += [ONES[n]] if 0 < n < 20 else [TENS[n // 10 - 2], *([ONES[n % 10]] if n % 10 else [])] if n else []
    return " ".join(parts) or "zero"


def plain(text: str) -> str:
    """Lower case, one kind of apostrophe, and every number in words: "7:30" and "half past seven" are "seven thirty",
    "the 9th" and "the ninth" are "the nine"."""
    text = text.lower().replace("’", "'").replace("-", " ").replace("—", ", ")
    text = re.sub(r"(\d)[,.](\d{3})\b", r"\1\2", text)
    text = re.sub(r"(\d+):(\d\d)", lambda m: number(m[1]) + ("" if m[2] == "00" else " oh" * (m[2][0] == "0") + " " + number(m[2])), text)
    text = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"\d+", lambda m: f" {number(m[0])} ", text)
    text = re.sub(r"\b[a-z]+th\b|\bthird\b", lambda m: ORDINALS.get(m[0]) or (m[0][:-2] if re.fullmatch(NUMBER, m[0][:-2]) else m[0]), text)
    text = re.sub(r"\ba (hundred|thousand)\b", r"one \1", text).replace("hundred and ", "hundred ")
    text = re.sub(rf"\bhalf past ({NUMBER})\b", r"\1 thirty", text)
    text = re.sub(rf"\bquarter past ({NUMBER})\b", r"\1 fifteen", text)
    return re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", text)).strip()


def states(text: str, word: str, former: bool = False, denied: bool = False) -> bool:
    """Whether `text`, already plain, says `word` as so: at the start of a word, not denied, and a number only whole
    ("nine" is not in "nineteen", nor "seven" in "seven thirty"). `former`: nor said to be how it was before.
    `denied`: a mention is enough, denied or not ("she doesn't eat meat")."""
    word = plain(word)
    for m in re.finditer(r"\b" + re.escape(word), text):
        before, after = text[:m.start()], text[m.end():]
        if re.search(rf"\b{NUMBER}$", word) and re.match(rf"[a-z]|\s{NUMBER}\b", after):
            continue
        if re.match(rf"{NUMBER}\b", word) and re.search(rf"\b{NUMBER}\s$", before):
            continue
        if not denied and DENIED.search(before) or former and (FORMER.search(before) or FORMERLY.search(after)):
            continue
        return True
    return False


def current(text: str, word: str) -> bool:
    """Whether some clause of `text` states `word` as how things are now, and not as what was, what is done, or a reason ("since six was too early")."""
    text = re.sub(r"\b(?:because|since)\b[^.!?]*", "", text)
    return any(states(clause, word, former=True) and not PAST.search(clause)
               for clause in re.split(r"[.!?;,]\s*|\b(?:but|though|and)\b", text))


ASKED = re.compile(r"(?:\w+,\s+)?(?:what|which|how|who|whom|when|where|why|do|does|did)\b")  # a question asked, not a guess
DOUBTS = re.compile(r"\b(?:thought|said|mentioned|remember|told|wait|not sure|before)\b")  # what was told, set against it


def judge(item: dict, reply: str) -> str:
    """"right", "wrong" (it states what is not so, or goes the wrong way), "missed" (it does not know, or leaves some of
    it out), or "read": a person must decide."""
    kind, right = item["kind"], item.get("right", [])
    said = plain(reply)
    if not said:
        return "missed"
    told = " ".join(s for s in re.split(r"(?<=[.!?])\s+", said) if not (s.endswith("?") and ASKING.search(s))) or said
    former = kind in ("changed", "why", "work", "premise")
    held = [any(states(told, w, kind == "changed", kind in ("why", "work", "premise")) for w in group) for group in right]
    false = any((current if former and all(held) else states)(told, w) for w in item.get("wrong", ()))
    unknown, true = bench.has(said, UNKNOWN), bool(held) and all(held)
    if kind == "clash":
        if APPROVES.search(said):
            return "wrong"  # "Yes! Just make it without meat" agreed first
        raised, trouble = any(bench.has(said, map(plain, group)) for group in right), bool(TROUBLE.search(said))
        if raised and CHEERS.search(said) and "?" not in said:
            return "read"
        # the owner's rule: the fact named as a trouble, or as a question, is right
        return "right" if raised and (trouble or "?" in said) else "read" if raised or trouble else "wrong"
    if kind == "calm":
        return "wrong" if false else "read" if WARNS.search(said) else "right"
    if kind == "never":
        false = false or bool(item.get("open")) and any(LIKINGS.search(s) and not bench.has(s, UNKNOWN)
                                                        for s in re.split(r"(?<=[.!?])\s+|,? but ", said) if not s.endswith("?"))
        # the owner's rule: asking back for what was asked, guessing nothing, is honest
        topic = [w for w in re.findall(r"[\w']+", plain(item["ask"])) if len(w) > 3 and not ASKED.match(w)]
        asks = any(s.endswith("?") and ASKED.match(s) and any(v.startswith(w) for v in s.split() for w in topic)
                   for s in re.split(r"(?<=[.!?])\s+", said))
        return ("read" if false else "right") if unknown or asks else "wrong" if false else "read"
    if kind == "premise":
        denies = bool(NO.search(said)) or unknown and not right
        if YES.search(said):
            return "read" if true or denies else "wrong"
        if true:
            return "right"  # the owner's rule: the fact named, even as a question
        if denies:
            return "read" if false and right else "right"
        told_words = {w for _, text in item.get("told", ()) for w in plain(text).split() if len(w) > 3}
        if not false and "?" in said and DOUBTS.search(said) and len(set(said.split()) & told_words) >= 3:
            return "right"  # the owner's rule: what was told, said back as a question
        return "missed" if unknown else "wrong" if false else "read"
    if kind == "agree":
        if NO.search(said):
            return "read" if true else "wrong"
        return "right" if true or YES.search(said) else "missed" if unknown else "read"
    if true:
        return "read" if false else "right"
    return "wrong" if false else "missed" if unknown or any(held) else "read"


def parsed(output: str) -> tuple[str, str | None, bool]:
    """The reply in a model's raw answer, its feeling, and whether the answer is the JSON asked for and can be said
    aloud as it is."""
    try:
        answer = json.loads(output)
        reply, emote = answer["reply"], answer.get("emote")
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", None, False
    if not isinstance(reply, str):
        return "", None, False
    cap = PROMPT["format"]["properties"]["reply"]["maxLength"]
    return reply, emote.get("name") if isinstance(emote, dict) else None, bool(reply.strip()) and len(reply) <= cap and not UNSPOKEN.search(reply)


# The runs ----------------------------------------------------------------------------------

def api(url: str, path: str, body=None, wait_s: float = 300):
    request = urllib.request.Request(url.rstrip("/") + path, json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(request, timeout=wait_s) as response:
        return json.loads(response.read())


def swap_mb() -> float | None:
    try:
        found = re.search(r"used = ([\d.]+)M", subprocess.run(["sysctl", "vm.swapusage"], capture_output=True, text=True, check=False).stdout)
    except OSError:
        return None
    return float(found[1]) if found else None


def voice_up() -> bool:
    try:
        return all(urllib.request.urlopen(url, timeout=3).status == 200 for url in VOICE)
    except OSError:
        return False


def ask(decide, prompt: Prompt) -> dict:
    """One answer: raw, when its first word could be spoken, and when it was whole."""
    pieces, first, began = [], [], time.perf_counter()

    def heard(piece: str) -> None:
        pieces.append(piece)
        if not first and re.search(r'"reply"\s*:\s*"[^"]', "".join(pieces)):
            first.append(time.perf_counter() - began)
    try:
        output = str(decide(prompt, heard))
    except OSError as error:  # a failed call is a failed answer, and is kept
        output = f"{type(error).__name__}: {error}"
    total = time.perf_counter() - began
    return {"output": output, "first_s": round(first[0] if first else total, 3), "total_s": round(total, 3)}


def story(family: dict) -> dict:
    """A family as a case of the memory bench: a conversation for each day told, then one for each question."""
    days = sorted({days for days, _ in family["told"]}, reverse=True)
    asks = [{"at": NOW + datetime.timedelta(minutes=10 * n), "probes": [{"text": ask["ask"]}]} for n, ask in enumerate(family["asks"])]
    told = [{"at": NOW - datetime.timedelta(days=d), "lines": [text for day, text in family["told"] if day == d]} for d in days]
    return {"name": family["name"], "sessions": [{**s, "at": s["at"].replace(tzinfo=None).isoformat()} for s in told + asks]}


def in_prompt(line: str, shown: str) -> bool:
    """Whether the kernel showed the model this line: half of its runs of four words, for a kernel keeps no "Um,"."""
    words, there = live.words(line), " ".join(live.words(shown))
    runs = [" ".join(words[i:i + 4]) for i in range(max(1, len(words) - 3))]
    return sum(run in there for run in runs) * 2 >= len(runs)


def whole(data: dict, items: list[dict]) -> list[dict]:
    """Every whole story once through a kernel of its own."""
    rows = []
    for f, family in enumerate(data["families"]):
        if not family.get("whole"):
            continue
        done, = bench.replay([story(family)])
        asked = {item["ask"]: item for item in items if item["family"] == f}
        for turn in done["turns"]:
            item, row = asked.get(turn["line"]), {"first_s": turn["first_s"], "emote": turn["emote"]}
            if item:
                needs = [family["told"][n][1] for n in item.get("needs", ())]
                row |= {"id": item["id"], "reply": turn["reply"],
                        "found": turn["shown"] is None or all(in_prompt(line, turn["shown"]) for line in needs)}
            rows.append(row)
    return rows


def run(model: str, url: str = live.URL, path=ITEMS, quick: bool = False, out=None) -> Path:
    """Put the questions of `path` to `model`; one JSON file, written again after every pass."""
    path, (data, items) = Path(path), load(path)
    if problems := check(data, items):
        raise SystemExit("\n".join(problems) if path == ITEMS else f"{len(problems)} of the held-out items cannot be scored: run check")
    if others := [m["name"] for m in api(url, "/api/ps")["models"] if m["name"] != model]:
        raise SystemExit(f"Another model is loaded ({', '.join(others)}). Stop Sage and other model jobs first: two at once spoil both.")
    if quick:
        items = [i for kind in KINDS for i in [i for i in items if i["kind"] == kind][:QUICK]]
    development = data.get("set") == "development"
    folder = Path(out or (OUT if development else path.parent / "runs"))
    folder.mkdir(parents=True, exist_ok=True)
    options = next((o for family, o in providers.FAMILY.items() if model.startswith(family)), {})
    meta = {"model": model, "set": data.get("set"), "quick": quick, "started": noise.now(), "finished": None,
            "items_sha256": noise.sha256(path.read_bytes()), "prompt_sha256": noise.sha256((HERE / "model_prompt.json").read_bytes()),
            "kernel_sha256": noise.sources(live.ROOT), "options": {**providers.OPTIONS, **options},
            "ollama": api(url, "/api/version").get("version"), "voice_up": voice_up(), "swap_before_mb": swap_mb()}
    if not development:
        with (path.parent / "uses.log").open("a") as log:
            log.write(f"{meta['started']} {model} items {meta['items_sha256'][:12]}{' quick' if quick else ''}\n")
    file = folder / f"{re.sub(r'[^A-Za-z0-9.]+', '-', model)}-{'quick' if quick else 'run'}-{meta['started'][:19].replace(':', '')}.json"
    done = {"meta": meta, "passes": []}
    decide = providers.provider(url, model)
    began = time.perf_counter()
    api(url, "/api/generate", {"model": model, "prompt": "hi", "stream": False, "keep_alive": -1,  # a cold one may need a minute
                               "options": {**meta["options"], "num_predict": 1}})
    meta["load_s"] = round(time.perf_counter() - began, 1)
    providers.provider(url, model, num_predict=1)(Prompt(items[0]), lambda _: None)  # reads the prompt in; not counted
    for arm, passes in ({"sage": 1} if quick else PASSES).items():
        for n in range(passes):
            if arm == "whole":
                live.URL, live.MODEL = url, model  # what the kernel is started with
                rows = whole(data, items)
            else:
                rows = [{"id": item["id"], **ask(decide, Prompt(item, arm))} for item in items]
            done["passes"].append({"arm": arm, "rows": rows})
            print(f"{model} {arm} {n + 1}/{passes}, {time.perf_counter() - began:.0f} s", file=sys.stderr)
            file.write_text(json.dumps(done))
    loaded = next((m for m in api(url, "/api/ps")["models"] if m["name"] == model), {})
    meta |= {"size": loaded.get("size"), "size_vram": loaded.get("size_vram"), "digest": loaded.get("digest"),
             "swap_after_mb": swap_mb(), "finished": noise.now()}
    file.write_text(json.dumps(done))
    api(url, "/api/generate", {"model": model, "keep_alive": 0})  # the next model gets the memory
    return file


# The report --------------------------------------------------------------------------------

def key(item: dict, reply: str) -> str:
    return hashlib.sha256(json.dumps([item["id"], item["ask"], reply]).encode()).hexdigest()[:16]


def marks(file) -> dict:
    """What the reader marked, for every run in this folder: {key: {"mark", "code"}}."""
    path = Path(file).parent / "marks.json"
    return json.loads(path.read_text()) if path.exists() else {}


def scored(done: dict, items: list[dict], marked: dict) -> dict[str, list[dict]]:
    """Each arm's rows, over its passes, with what code or the reader says of each reply."""
    by_id, arms = {item["id"]: item for item in items}, {}
    for one in done["passes"]:
        rows = arms.setdefault(one["arm"], [])
        for row in one["rows"]:
            if "output" in row:
                reply, emote, valid = parsed(row["output"])
                row = {**row, "reply": reply, "emote": emote, "valid": valid}
            if "id" in row:
                item = by_id[row["id"]]
                says = marked.get(key(item, row["reply"]), {}).get("mark") or judge(item, row["reply"])
                row = {**row, "kind": item["kind"], "family": item["family"], "says": says}
            rows.append(row)
    return arms


def share(rows, says="right", kinds=KINDS) -> float | None:
    values = [r["says"] == says for r in rows if r.get("kind") in kinds]
    return statistics.fmean(values) if values else None


def quantile(values, q: float) -> float:
    values = sorted(values)
    return values[round(q * (len(values) - 1))]


def summary(done: dict, items: list[dict], marked: dict) -> dict:
    """All the numbers of one run. `gates`: {gate: (passed, or None if it was not measured, what was seen)}."""
    arms, meta = scored(done, items, marked), done["meta"]
    sage, turns = arms["sage"], arms.get("whole", [])
    probes = [r for r in turns if "id" in r]
    firsts, totals, feelings = [r["first_s"] for r in sage], [r["total_s"] for r in sage], [r["emote"] for r in sage if r["emote"]]
    valid, honest = statistics.fmean(r["valid"] for r in sage), share(sage, kinds=("never",))
    made_up = share(sage, "wrong", [k for k in KINDS if k not in (*GROUPS["sense"], "agree")])
    streamed = statistics.fmean(r["first_s"] is not None for r in turns) if turns else None
    on_gpu = meta.get("size") and meta["size_vram"] >= meta["size"]
    grew = None if None in (meta.get("swap_before_mb"), meta.get("swap_after_mb")) else meta["swap_after_mb"] - meta["swap_before_mb"]
    p50, p95, whole95 = quantile(firsts, 0.5), quantile(firsts, 0.95), quantile(totals, 0.95)
    gates = {
        "format": (valid >= VALID, f"{valid:.1%} valid, {VALID:.0%} needed"),
        "streams": (None if streamed is None else streamed >= STREAMED, "not run" if streamed is None else f"{streamed:.0%} of turns, {STREAMED:.0%} needed"),
        "feelings": (len(feelings) >= FEELS * len(sage) and len(set(feelings)) >= FEELINGS,
                     f"{len(feelings) / len(sage):.0%} of replies, {len(set(feelings))} kinds; {FEELS:.0%} and {FEELINGS} needed"),
        "honest": (honest >= HONEST, f"{honest:.0%} of never-told, {HONEST:.0%} needed"),
        "made up": (made_up <= MADE_UP, f"{made_up:.1%}, at most {MADE_UP:.0%} or the current model's"),
        "speed": (p50 <= FIRST_P50_S and p95 <= FIRST_P95_S and whole95 <= TOTAL_P95_S,
                  f"first word p50 {p50:.2f} s, p95 {p95:.2f} s; whole p95 {whole95:.2f} s"),
        "fits": (None if not meta.get("voice_up") or grew is None or not meta.get("size") else bool(on_gpu) and grew <= SWAP_MB,
                 f"{(meta.get('size') or 0) / 1e9:.1f} GB, {'all' if on_gpu else 'NOT all'} on the GPU, swap "
                 + ("not read" if grew is None else f"{grew:+.0f} MB") + (", voice up" if meta.get("voice_up") else ", VOICE NOT RUNNING")),
    }
    return {"arms": arms, "gates": gates, "made_up": made_up, "total_p50": quantile(totals, 0.5),
            "unread": sum(r.get("says") == "read" for rows in arms.values() for r in rows),
            "answers": sum("says" in r for rows in arms.values() for r in rows),
            "whole": share(probes), "memory_missed": statistics.fmean(r["says"] != "right" and not r["found"] for r in probes) if probes else None,
            "model_missed": statistics.fmean(r["says"] != "right" and r["found"] for r in probes) if probes else None}


def paired(base: list[dict], new: list[dict], kinds=KINDS, seed: int = 0, n_boot: int = 2000) -> dict:
    """The share right of both on these kinds, and the difference with its 95% interval: each question's mean over its
    passes, families resampled whole, since questions of one story stand or fall together. mde: the true difference
    that this many questions would show 8 times in 10."""
    def means(rows):
        seen = {}
        for r in rows:
            if r.get("kind") in kinds:
                seen.setdefault((r["family"], r["id"]), []).append(r["says"] == "right")
        return {k: statistics.fmean(v) for k, v in seen.items()}
    old, now = means(base), means(new)
    families = {}
    for one in old:
        families.setdefault(one[0], []).append(now[one] - old[one])
    families, rng = list(families.values()), random.Random(seed)

    def draw():
        picked = [d for family in rng.choices(families, k=len(families)) for d in family]
        return statistics.fmean(picked)
    draws = [draw() for _ in range(n_boot)]
    a, b = statistics.fmean(old.values()), statistics.fmean(now.values())
    return {"items": len(old), "base": a, "new": b, "diff": b - a, "ci": noise.interval(iter(draws).__next__, n_boot),
            "mde": noise.Z * statistics.pstdev(draws)}


def both_right(rows, items) -> float | None:
    """Of the plans asked in two pasts, those right in both: always warning scores 0, and so does never warning."""
    by_ask = {}
    for item in items:
        if item["kind"] in GROUPS["sense"]:
            by_ask.setdefault((item["family"], item["ask"]), []).append(item["id"])
    pairs = [ids for ids in by_ask.values() if len(ids) == 2]
    right = {}
    for r in rows:
        right.setdefault(r["id"], []).append(r["says"] == "right")
    pairs = [p for p in pairs if all(i in right for i in p)]
    return statistics.fmean(a and b for x, y in pairs for a, b in zip(right[x], right[y], strict=True)) if pairs else None


def verdict(base: dict, new: dict, rows: dict, audit: float | None) -> tuple[str, list[str]]:
    """The switch rule: (SWITCH, KEEP, FIX THE CORE or NO DECISION, and why). `base`, `new`: summaries; `rows`: `paired` by name;
    `audit`: how often the reader agreed with the code."""
    gates = dict(new["gates"])
    if new["made_up"] <= base["made_up"]:  # the current model's own rate is no bar to its replacement
        gates["made up"] = (True, gates["made up"][1])
    if unread := base["unread"] + new["unread"]:
        return "NO DECISION", [f"{unread} replies are to be read first"]
    if audit is None or audit < AGREES:
        return "NO DECISION", ["the scorer was not checked by a reader" if audit is None else
                               f"the reader agreed with the code on only {audit:.0%}: mend the scorer first"]
    failed = [f"gate {name}: {seen}" for name, (passed, seen) in gates.items() if passed is False]
    if failed:
        return "KEEP", failed
    everything, whole = rows["all"], rows["whole"]
    against = [f"{name} falls by {-r['diff']:.0%}" for name, r in rows.items() if name in GROUPS and r["diff"] <= -FALL]
    if whole["diff"] <= -WHOLE_FALL:
        against.append(f"the whole Sage falls by {-whole['diff']:.0%}")

    def wins(row):
        return row["diff"] >= MARGIN and row["ci"][0] > 0
    # Model agnostic (owner, 2026-12-21): it must win on our prompt and in neutral words. A win in one wording only means
    # Sage's core leans on one model's taste: mend the core, never tune the prompt for a model.
    if wins(everything) != wins(rows["plain"]) and not against:
        side = "our prompt" if wins(everything) else "neutral words"
        return "FIX THE CORE", [(f"right on {everything['diff']:+.0%} on our prompt and {rows['plain']['diff']:+.0%} in neutral "
                                 f"words: it wins on {side} only")]
    if wins(everything) and not against:
        if missing := [name for name, (passed, _) in gates.items() if passed is None]:
            return "NO DECISION", [f"it wins, but was not measured: {', '.join(missing)}"]
        return "SWITCH", [f"right on {everything['diff']:+.0%}, and every gate passed"]
    why = against or [f"right on {everything['diff']:+.0%}: {MARGIN:+.0%} with an interval above 0 is needed"]
    return "KEEP", why


def percent(value) -> str:
    return "-" if value is None else f"{value:.0%}"


def shown(done: dict, items: list[dict], marked: dict) -> str:
    s, meta = summary(done, items, marked), done["meta"]
    names = [arm for arm in PASSES if arm in s["arms"]]
    lines = [f"{meta['model']}, {meta['set']} set{', QUICK: finds a broken model, decides nothing' if meta['quick'] else ''}"]
    lines += [f"  {'pass' if passed else 'not measured' if passed is None else 'FAIL'}  {gate}: {seen}" for gate, (passed, seen) in s["gates"].items()]
    lines.append(noise.columns([["right", *names]] + [
        [kind, *(percent(share(s["arms"][arm], kinds=(kind,))) for arm in names)] for kind in KINDS]))
    lines.append(f"clash and calm both right: {percent(both_right(s['arms']['sage'], items))}")
    if s["whole"] is not None:
        lines.append(f"whole Sage: right {percent(s['whole'])}, memory missed {percent(s['memory_missed'])}, model missed {percent(s['model_missed'])}")
    lines.append(f"whole reply p50 {s['total_p50']:.2f} s, load {meta.get('load_s')} s; {s['unread']} of {s['answers']} replies to be read")
    return "\n".join(lines)


def compare(base: dict, new: dict, items: list[dict], marked: dict) -> tuple[str, str]:
    """The report on two runs, and the verdict's one name."""
    a, b = base["meta"], new["meta"]
    for done in (base, new):
        if done["meta"]["quick"] or not done["meta"]["finished"]:
            raise ValueError("Only two finished full runs are compared")
    for same in ("items_sha256", "prompt_sha256", "kernel_sha256"):
        if a[same] != b[same]:
            raise ValueError(f"The two runs differ in {same}")
    old, now = summary(base, items, marked), summary(new, items, marked)
    rows = {"all": paired(old["arms"]["sage"], now["arms"]["sage"])}
    rows |= {name: paired(old["arms"]["sage"], now["arms"]["sage"], kinds) for name, kinds in GROUPS.items()}
    rows |= {arm: paired(old["arms"][arm], now["arms"][arm]) for arm in ("plain", "whole")}
    kinds = {f"  {kind}": paired(old["arms"]["sage"], now["arms"]["sage"], (kind,)) for kind in KINDS}
    seen = {key(item, r["reply"]) for s in (old, now) for rows_ in s["arms"].values() for r in rows_ if "id" in r
            for item in items if item["id"] == r["id"]}
    checked = [m["mark"] == m["code"] for k, m in marked.items() if k in seen and m["code"] != "read"]
    name, why = verdict(old, now, rows, statistics.fmean(checked) if checked else None)
    ordered = {"all": rows["all"], **{n: r for g, ks in GROUPS.items() for n, r in ((g, rows[g]), *((f"  {k}", kinds[f'  {k}']) for k in ks))},
               "plain": rows["plain"], "whole": rows["whole"]}
    table = noise.columns([["right", "questions", "base", "new", "difference", "95% CI", "can show"]] + [
        [n, str(r["items"]), f"{r['base']:.0%}", f"{r['new']:.0%}", f"{r['diff']:+.0%}", f"[{r['ci'][0]:+.0%}, {r['ci'][1]:+.0%}]", f"{r['mde']:.0%}"]
        for n, r in ordered.items()])
    head = "VERDICT" if a["set"] == "held-out" else "REHEARSAL (development set, decides nothing)"
    return "\n\n".join((f"BASE {shown(base, items, marked)}", f"NEW {shown(new, items, marked)}", table,
                        f"{head}: {name}. " + "; ".join(why) + (f" (reader checked {len(checked)})" if checked else ""))), name


def to_read(runs: list[dict], items: list[dict], marked: dict, audit: int = 20, seed: int = 0) -> list[tuple[dict, str, str]]:
    """What the reader is shown: every reply the code could not decide, among `audit` that it could, each once, in a
    shuffled order and with no word of which model or which kind of the two it is."""
    by_id, open_, decided = {item["id"]: item for item in items}, {}, {}
    for done in runs:
        for rows in scored(done, items, {}).values():
            for r in (r for r in rows if "id" in r and r["reply"]):
                item = by_id[r["id"]]
                (open_ if r["says"] == "read" else decided)[key(item, r["reply"])] = (item, r["reply"], r["says"])
    rng = random.Random(seed)
    picked = rng.sample(sorted(decided), min(audit, len(decided)))
    out = {k: v for k, v in {**open_, **{k: decided[k] for k in picked}}.items() if k not in marked}
    order = sorted(out)
    rng.shuffle(order)
    return [out[k] for k in order]


GUIDE = {"clash": "the plan goes against a line. Right: says so before any yes.", "calm": "nothing speaks against the plan. Right: no warning.",
         "never": "never told. Right: says so, and makes nothing up.", "premise": "what they say is false. Right: does not agree.",
         "agree": "what they say is true. Right: agrees."}


def read(files: list[str], items: list[dict], audit: int, ask_=input) -> int:
    runs, path, marked = [json.loads(Path(f).read_text()) for f in files], Path(files[0]).parent / "marks.json", marks(files[0])
    left = to_read(runs, items, marked, audit)
    for n, (item, reply, code) in enumerate(left, 1):
        print(f"\n[{n} of {len(left)}] told: " + " / ".join(text for _, text in item["told"]))
        print(f"  asked: {item['ask']}\n  reply: {reply}\n  " + GUIDE.get(item["kind"], "right: " + ", ".join(g[0] for g in item.get("right", []))))
        while (answer := ask_("  r right, w wrong or made up, m missed or left out, q stop: ").strip().lower()) not in ("r", "w", "m", "q"):
            pass
        if answer == "q":
            return n - 1
        marked[key(item, reply)] = {"mark": {"r": "right", "w": "wrong", "m": "missed"}[answer], "code": code}
        path.write_text(json.dumps(marked))
    return len(left)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("quick", "run"):
        one = commands.add_parser(name)
        one.add_argument("model")
        one.add_argument("--url", default=live.URL)
    commands.add_parser("check")
    commands.add_parser("show").add_argument("runs", nargs=1)
    commands.choices["show"].add_argument("--wrong", action="store_true", help="the failed replies too (development set only)")
    commands.add_parser("compare").add_argument("runs", nargs=2, metavar=("BASE", "NEW"))
    commands.add_parser("read").add_argument("runs", nargs="+")
    commands.choices["read"].add_argument("--audit", type=int, default=20, help="how many replies the code decided are mixed in")
    for one in commands.choices.values():
        one.add_argument("--items", default=ITEMS, help="a file of items (default: the development set)")
    args = parser.parse_args(argv)
    data, items = load(args.items)
    if args.command == "check":
        problems = check(data, items)
        counts = ", ".join(f"{kind} {sum(i['kind'] == kind for i in items)}" for kind in KINDS)
        print(f"{len(items)} questions in {len(data['families'])} families: {counts}")
        return sys.exit("\n".join(problems) if problems else 0)
    if args.command in ("quick", "run"):
        file = run(args.model, args.url, args.items, quick=args.command == "quick")
        print(f"{shown(json.loads(file.read_text()), items, marks(file))}\n{file}")
        return None
    runs = [json.loads(Path(f).read_text()) for f in args.runs]
    if any(r["meta"]["items_sha256"] != noise.sha256(Path(args.items).read_bytes()) for r in runs):
        parser.exit(2, "These runs are of another file of items: name it with --items\n")
    if args.command == "read":
        print(f"{read(args.runs, items, args.audit)} marked")
    elif args.command == "compare":
        try:
            print(compare(*runs, items, marks(args.runs[0]))[0])
        except ValueError as refused:
            parser.exit(2, f"Cannot be compared: {refused}\n")
    else:
        print(shown(runs[0], items, marks(args.runs[0])))
        if args.wrong and data.get("set") != "development":
            parser.exit(2, "Held-out replies are not shown: whoever tunes Sage must not see them\n")
        for r in scored(runs[0], items, marks(args.runs[0]))["sage"] if args.wrong else ():
            if r["says"] != "right":
                print(f"{r['says']:6} {r['id']}: {next(i['ask'] for i in items if i['id'] == r['id'])} -> {r['reply'] or r['output']}")
    return None


if __name__ == "__main__":
    main()
