"""The prompt lock: the exact requests the whole layer of model_bench sends a model, hashed (preregistered §37).

    python3 -m evals.prompt_lock write    run the whole layer against a fake model; evals/prompts.lock
    python3 -m evals.prompt_lock check    the same, compared: exit 1 naming each changed, added or removed request

A model guard is run only for a change whose lock differs; a change with an identical lock is judged by its
targeted test alone. No model runs: a stdlib fake answers /api/chat with {"reply": "Okay."} and /api/embed with
vectors made from the sha256 of each text, and keeps every body. A request is its whole body as canonical JSON
(sorted keys) without keep_alive, stream and timings; its key is the story's name and its place in the story.
"""

import argparse
import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from evals import memory_bench as bench
from evals import model_bench
from evals import test_live_conversation as live

LOCK = Path(__file__).resolve().parent / "prompts.lock"
MODEL = "qwen3:4b-instruct"  # the model the bench is run for; its family picks the sampling options
EMBED = "all-minilm"         # as compose.yaml: recall by meaning is on
VOLATILE = ("keep_alive", "stream", "timings")
REPLY = json.dumps({"reply": "Okay."})


def digest(body: dict) -> str:
    kept = {k: v for k, v in body.items() if k not in VOLATILE}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()


def vector(text: str) -> list[float]:
    return [b / 255 for b in hashlib.sha256(text.encode()).digest()[:8]]


class Fake:
    """A model that logs each body it is sent, per path, in order."""

    def __init__(self):
        self.bodies, outer = [], self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append((self.path, body))
                if self.path == "/api/embed":
                    data = json.dumps({"embeddings": [vector(t) for t in body["input"]]}).encode() + b"\n"
                else:
                    data = b"".join(json.dumps({"message": {"role": "assistant", "content": piece}, "done": not piece}).encode()
                                    + b"\n" for piece in (REPLY, ""))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def requests(stories: int | None = None) -> dict[str, str]:
    """{key: sha256} of every model request of the whole layer (its first `stories` stories, if given).
    ponytail: the kernel's clock still runs within a session (memory_bench.Kernel), and prompts show the minute;
    sessions start on the minute and last seconds against the fake, so the lock holds. Freeze the clock if it flakes."""
    data, _ = model_bench.load()
    fake, out = Fake(), {}
    env = {"SAGE_MODEL": MODEL, "SAGE_EMBED_MODEL": EMBED, "SAGE_CHARACTER": os.environ.get("SAGE_CHARACTER", "")}
    try:
        with mock.patch.multiple(live, URL=fake.url, MODEL=MODEL), mock.patch.dict(os.environ, env):
            if not env["SAGE_CHARACTER"]:
                del os.environ["SAGE_CHARACTER"]
            for family in [f for f in data["families"] if f.get("whole")][:stories]:
                fake.bodies.clear()
                bench.replay([model_bench.story(family)])
                counts = {}
                for path, body in fake.bodies:
                    kind = path.rsplit("/", 1)[-1]
                    counts[kind] = counts.get(kind, -1) + 1
                    out[f"{family['name'].replace(' ', '-')}/{kind}-{counts[kind]}"] = digest(body)
    finally:
        fake.close()
    return out


def write(lock: Path, found: dict) -> None:
    lock.write_text(f"model {MODEL}\n" + "".join(f"{key} {sha}\n" for key, sha in found.items()))


def read(lock: Path) -> dict:
    return dict(line.split(" ") for line in lock.read_text().splitlines()[1:])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("write", "check"))
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--stories", type=int, help="only the first N stories (for tests)")
    args = parser.parse_args(argv)
    found = requests(args.stories)
    if args.action == "write":
        write(args.lock, found)
        print(f"{len(found)} requests in {args.lock}")
        return 0
    if not args.lock.exists():
        print(f"no lock at {args.lock}: run write")
        return 1
    old = read(args.lock)
    diff = {"changed": [k for k in found if k in old and old[k] != found[k]],
            "added": [k for k in found if k not in old], "removed": [k for k in old if k not in found]}
    for name, keys in diff.items():
        print(f"{name} {len(keys)}" + (": " + " ".join(keys) if keys else ""))
    return 1 if any(diff.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
