"""HaluMem, a public benchmark of memory that also counts what was made up, put to a throwaway kernel.

    python3 -m evals.halumem ~/bench-data/HaluMem-Medium.jsonl --limit 2     two conversations: does it run at all
    python3 -m evals.halumem ~/bench-data/HaluMem-Medium.jsonl               all 20 people; run it again to go on

It writes the file HaluMem's own evaluation.py reads (github.com/MemTensor/HaluMem, eval/), and scores nothing.
The data is CC BY-NC-ND 4.0: it stays outside this repository, and so do the results, which hold its text.

The dataset says both sides of every conversation, so no model may answer them anew. The kernel's model server is
a stand-in on this machine: while a conversation is replayed it gives the dataset's own reply at once; the
memory writer's calls and the questions go on to the real Ollama, unchanged. Once a conversation is closed and
written, each question is asked of a copy of the kernel's state, so no question or answer is ever remembered.

Told as a new person would tell it: typed, with no voiceprint. It loads a model: never while Sage is live.
"""

import argparse
import copy
import datetime
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from evals import memory_bench as bench
from evals import noise
from evals import test_live_conversation as live

RESULTS, META = "sage_eval_results.jsonl", "meta.json"
# The other systems are given the person's name beside the question; Sage is told it the way a person would.
ASKED = "I'm {name}. {question}"
BODY = {"senses": [], "tools": [], "output": {"medium": "text", "max_chars": 4000}}  # as long a reply as the dataset's
PACE_S = 0.2  # a replayed reply takes this long: the kernel takes 10 events a second from a body, a turn is two


class StandIn:
    """The model server the kernel is given. `scripted`: what it answers a turn with; None sends the turn on to
    Ollama at `url`. The memory writer is always sent on. `shown`: all the last turn's prompt held."""

    def __init__(self, url: str):
        self.scripted, self.shown, self.failed, stand_in = None, "", "", self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                sent = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.loads(sent)
                writer = "operations" in (body.get("format") or {}).get("required", ())
                warm = body["options"].get("num_predict") == 1  # the kernel filling the prompt cache: no turn
                if not (writer or warm):
                    stand_in.shown = "\n".join(message["content"] for message in body["messages"])
                if stand_in.scripted is not None and not writer:
                    time.sleep(0 if warm else PACE_S)
                    return self.answer([json.dumps({"message": {"role": "assistant", "content": piece}, "done": not piece})
                                        .encode() + b"\n" for piece in (json.dumps({"reply": stand_in.scripted}), "")])
                try:
                    with urllib.request.urlopen(urllib.request.Request(
                            url.rstrip("/") + self.path, sent, {"Content-Type": "application/json"}), timeout=300) as real:
                        self.answer(real)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the kernel hung up, as it does on its writer when a turn starts
                except OSError as caught:
                    stand_in.failed = f"{type(caught).__name__}: {caught}"
                    self.send_error(502)

            def answer(self, lines):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for line in lines:
                    self.wfile.write(line)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    def check(self) -> None:
        if self.failed:
            raise RuntimeError(f"The model did not answer, so nothing of this person is kept: {self.failed}")


class Typed(bench.Kernel):
    """The memory bench's throwaway kernel, with a body that types."""

    @classmethod
    def boot(cls, manifest, state=None) -> int:
        return super().boot(BODY, state)

    @classmethod
    def say(cls, line: str) -> str:
        cls.said += 1
        since = cls.call("GET", "/v1/effects?since=0")[1]["sequence"]
        return cls.turn(f"halumem{cls.port}-{cls.said}", line, since, input={"medium": "text"},
                        marks={"Sage-Addressed": "1"})["reply"]


class Copy(Typed):
    """A second kernel, on a copy of the first one's state."""


def when(text: str) -> float:
    return datetime.datetime.strptime(text, "%b %d, %Y, %H:%M:%S").replace(tzinfo=datetime.UTC).timestamp()


def ask(stand_in: StandIn, line: str) -> tuple[str, list[str], float]:
    """What the kernel answers to `line` with the memory it has now, which of its memories it put before the
    model, and how long that took. Asked of a copy: the kernel itself never hears it."""
    with tempfile.TemporaryDirectory() as folder:
        with (closing(sqlite3.connect(Path(Typed.state) / "kernel.sqlite3")) as state,
              closing(sqlite3.connect(Path(folder) / "kernel.sqlite3")) as copied):
            state.backup(copied)
        Copy.clock, Copy.said, stand_in.shown = Typed.clock, 0, ""
        Copy.start(Typed.root, folder)
        try:
            started = time.monotonic()
            reply = Copy.say(line)
            took = (time.monotonic() - started) * 1000
        finally:
            Copy.stop()
        stand_in.check()
        return reply, [text for text in bench.remembered(bench.checkpoint(folder)) if text in stand_in.shown], took


def person(user: dict, stand_in: StandIn, kernel: Path, counts: dict, wait_s: float = 120.0) -> dict:
    """One person of the dataset, all their conversations in order, as HaluMem's own adapters write them."""
    name = re.search(r"Name:\s*(.*?); Gender:", user["persona_info"])[1].strip()
    done, known = [], []
    with tempfile.TemporaryDirectory() as folder:
        Typed.clock, Typed.said = str(Path(folder) / "clock"), 0
        # The kernel's clock never goes back, so it starts at the first conversation, which may be long ago.
        Path(Typed.clock).write_text(repr(when(user["sessions"][0]["start_time"]) - time.time()))
        Typed.start(kernel, str(Path(folder) / "state"))
        try:
            for session in user["sessions"]:
                Typed.set(when(session["start_time"]))
                started, dialogue = time.monotonic(), session["dialogue"]
                for said, answered in zip(dialogue[::2], dialogue[1::2], strict=True):
                    if (said["role"], answered["role"]) != ("user", "assistant"):
                        raise ValueError("A conversation that is not one line each in turn")
                    stand_in.scripted = answered["content"]
                    reply = Typed.say(said["content"])
                    counts["lines"] += 1
                    counts["unanswered"] += not reply
                    counts["replies_changed"] += bool(reply) and reply != answered["content"]
                Typed.set(Typed.now() + bench.IDLE_S + 1)  # quiet for long enough: the conversation is over
                deadline = time.monotonic() + wait_s  # then it goes on, and the conversation is counted as unsettled
                while not (stand_in.failed or bench.settled(bench.checkpoint(Typed.state))) and time.monotonic() < deadline:
                    Typed.settle(1)
                stand_in.check()
                state = bench.checkpoint(Typed.state)
                counts["unsettled"] += not bench.settled(state)
                before, known = known, bench.remembered(state)
                kept = {"memory_points": copy.deepcopy(session["memory_points"]), "dialogue": dialogue,
                        "extracted_memories": [text for text in known if text not in before],
                        "add_dialogue_duration_ms": (time.monotonic() - started) * 1000}
                stand_in.scripted = "Okay."  # what is in reach of an updated point is read off the prompt: no model
                for point in kept["memory_points"]:
                    if point["is_update"] != "False" and point["original_memories"]:
                        point["memories_from_system"] = ask(stand_in, point["memory_content"])[1]
                stand_in.scripted = None
                for question in session.get("questions", ()):
                    reply, shown, took = ask(stand_in, ASKED.format(name=name, question=question["question"]))
                    counts["questions_unanswered"] += not reply
                    kept.setdefault("questions", []).append(
                        {**question, "context": f"Memories for user {name}:\n\n" + "\n".join(shown),
                         "system_response": reply, "response_duration_ms": took})
                done.append(kept)
                print(f"{name}: {len(done)} of {len(user['sessions'])} conversations", file=sys.stderr)
        finally:
            Typed.stop()
    return {"uuid": user["uuid"], "user_name": name, "sessions": done}


def save(path: Path, text: str) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(text)
    os.replace(new, path)  # whole, or not there


def run(data, out, url: str, model: str, limit: int | None = None, kernel=None) -> None:
    """Every person of `data` who is not in `out` yet. `limit`: the first person's first conversations only."""
    data, out, kernel = Path(data).resolve(), Path(out), Path(kernel or live.ROOT).resolve()
    if live.ROOT.resolve() in data.parents:
        raise ValueError("Keep the dataset outside the repository: its licence does not let it be published here")
    users = [json.loads(line) for line in data.read_text().split("\n") if line.strip()]
    if limit:
        users = [{**users[0], "sessions": users[0]["sessions"][:limit]}]
    same = {"benchmark": "HaluMem", "data_sha256": hashlib.sha256(data.read_bytes()).hexdigest(), "limit": limit,
            "sample": bool(limit), "model": model, "kernel_sha256": noise.sources(kernel), "asked_as": ASKED,
            "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "character_sha256": hashlib.sha256(Path(os.environ.get("SAGE_CHARACTER")
                                                    or kernel / "sage" / "character.json").read_bytes()).hexdigest()}
    out.mkdir(parents=True, exist_ok=True)
    meta = (json.loads((out / META).read_text()) if (out / META).exists() else
            {**same, "started": noise.now(), "complete": False, "counts": dict.fromkeys(
                ("lines", "unanswered", "replies_changed", "unsettled", "questions_unanswered"), 0)})
    if odd := [key for key in same if meta.get(key) != same[key]]:
        raise ValueError(f"{out} holds another run, which differs in {', '.join(odd)}: give this one its own --out")
    results = (out / RESULTS).read_text().split("\n")[:-1] if (out / RESULTS).exists() else []
    save(out / META, json.dumps(meta, indent=1))
    have = {json.loads(line)["uuid"] for line in results}
    with StandIn(url) as stand_in:
        live.URL, live.MODEL, real = stand_in.url, model, (live.URL, live.MODEL)
        try:
            for user in users:
                if user["uuid"] in have:
                    continue
                counts = dict(meta["counts"])
                results.append(json.dumps(person(user, stand_in, kernel, counts), ensure_ascii=False))
                save(out / RESULTS, "\n".join(results) + "\n")
                meta["counts"] = counts
                save(out / META, json.dumps(meta, indent=1))
        finally:
            live.URL, live.MODEL = real
    meta.update(complete=True, finished=meta.get("finished") or noise.now())
    save(out / META, json.dumps(meta, indent=1))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data", help="HaluMem-Medium.jsonl, from huggingface.co/datasets/IAAR-Shanghai/HaluMem")
    parser.add_argument("--out", help="a folder (default: evals/local/halumem, or halumem-sample with --limit)")
    parser.add_argument("--limit", type=int, help="only the first person's first LIMIT conversations: never a score")
    parser.add_argument("--kernel", help="the checkout whose kernel is measured (default: this one)")
    parser.add_argument("--url", default=live.URL)
    parser.add_argument("--model", default=live.MODEL)
    args = parser.parse_args(argv)
    out = args.out or live.HERE / "local" / ("halumem-sample" if args.limit else "halumem")
    try:
        run(args.data, out, args.url, args.model, args.limit, args.kernel)
    except (OSError, ValueError, RuntimeError) as refused:
        sys.exit(f"{type(refused).__name__}: {refused}")


if __name__ == "__main__":
    main()
