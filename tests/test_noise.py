"""evals/noise.py: how far a model-backed eval moves from run to run, on a fake model whose replies vary."""

import contextlib
import hashlib
import io
import itertools
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from evals import noise

ROOT = Path(__file__).resolve().parents[1]
# What the fake model says, one after the other for as long as it is asked: the runs differ because these do.
SCRIPT = ("Tell me more about the lighthouse?", "Okay.", "I like how the rain sounds on a tin roof.",
          "Hm, that was a long week then.", "Pancakes sound good to me!", "Sure.", "What happened after that?")


class VaryingOllama:
    def __init__(self):
        replies = itertools.cycle(SCRIPT)

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                content = json.dumps({"reply": next(replies)})
                # In two pieces, so a reply can be spoken over, and no faster than the kernel takes a device's events.
                try:
                    for piece in (content[:20], content[20:], ""):
                        self.wfile.write(json.dumps({"message": {"role": "assistant", "content": piece},
                                                     "done": not piece}).encode() + b"\n")
                        self.wfile.flush()
                        time.sleep(0.1)
                except BrokenPipeError:
                    pass  # spoken over: the kernel hung up

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class RunTests(unittest.TestCase):
    def test_k_runs_write_k_records_of_counts_and_values_and_no_text(self):
        fake = VaryingOllama()
        self.addCleanup(fake.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        out = Path(directory.name) / "noise" / "first_run.jsonl"
        with contextlib.redirect_stderr(io.StringIO()):  # its progress lines
            noise.run("first_run", 2, fake.url, "qwen3:fake", out)
        records = [json.loads(line) for line in out.read_text().splitlines()]
        self.assertEqual([r["run"] for r in records], [0, 1])
        for record in records:
            with self.subTest(run=record["run"]):
                self.assertEqual(set(record), {"eval", "run", "started", "finished", "model", "temperature",
                                               "fixtures_sha256", "character_sha256", "cases", "metrics"})
                self.assertEqual((record["eval"], record["model"], record["temperature"], record["cases"]),
                                 ("first_run", "qwen3:fake", 0.7, 17))
                self.assertRegex(record["fixtures_sha256"], r"^[0-9a-f]{64}$")
                self.assertEqual(record["character_sha256"],
                                 hashlib.sha256((ROOT / "sage" / "character.json").read_bytes()).hexdigest())
                self.assertLessEqual(record["started"], record["finished"])
                self.assertLessEqual({"replied", "reply_chars", "question", "echoes"}, set(record["metrics"]))
                for name, metric in record["metrics"].items():
                    with self.subTest(metric=name):
                        self.assertEqual(set(metric), {"value", "cases"})
                        self.assertEqual(len(metric["cases"]), 17)
                        scored = [v for v in metric["cases"] if v is not None]
                        self.assertTrue(all(type(v) in (int, float) for v in scored), scored)
                        self.assertAlmostEqual(metric["value"], sum(scored) / len(scored))
                # Two lines are spoken over, so they have no reply to score; every other one was answered.
                self.assertEqual(record["metrics"]["reply_chars"]["cases"].count(None), 2)
                self.assertEqual(record["metrics"]["replied"]["value"], 1)
                self.assertLessEqual({v for v in record["metrics"]["reply_chars"]["cases"] if v is not None},
                                     set(map(len, SCRIPT)))
        self.assertEqual(records[0]["fixtures_sha256"], records[1]["fixtures_sha256"])
        self.assertNotEqual(records[0]["metrics"]["reply_chars"], records[1]["metrics"]["reply_chars"])
        written = out.read_text().lower()
        lines = json.loads((ROOT / "evals" / "first_run.json").read_text())["lines"]
        for text in (*SCRIPT, *lines):
            with self.subTest(text=text):
                self.assertNotIn(text.lower(), written)


if __name__ == "__main__":
    unittest.main()
