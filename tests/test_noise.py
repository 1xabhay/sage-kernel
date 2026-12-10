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


def records(*runs, fixtures="f" * 64) -> list[dict]:
    """Records as `run` writes them, one per run, each a {metric: its value in every case}."""
    return [{"eval": "tiny", "run": index, "started": "2026-12-10T10:00:00+00:00", "finished": "2026-12-10T10:01:00+00:00",
             "model": "fake", "temperature": 0.7, "fixtures_sha256": fixtures, "character_sha256": "c" * 64,
             "cases": 4, "metrics": {name: {"value": sum(cases) / len(cases), "cases": cases}
                                     for name, cases in run.items()}}
            for index, run in enumerate(runs)]


class ReportTests(unittest.TestCase):
    def test_mean_spread_interval_and_detectable_difference_match_the_hand_computed_ones(self):
        """Four runs engage in 1, 1, 3 and 3 of 4 cases: 0.25, 0.25, 0.75, 0.75.
        Mean 0.5. Spread: sqrt(4 * 0.25^2 / 3) = 0.288675. Interval: a resample of four runs is all 0.25 one time
        in 16, more than 2.5%, so the 2.5th percentile of the resampled means is 0.25, and likewise 0.75 above.
        Detectable difference, each side run K times: (1.959964 + 0.841621) * spread * sqrt(2 / K), so 0.571871 at
        K = 4 and 0.404374 at 8."""
        row, = noise.report(records(*({"engages": cases} for cases in ([1, 0, 0, 0], [0, 1, 0, 0], [1, 1, 1, 0],
                                                                        [0, 1, 1, 1]))))
        self.assertEqual((row["metric"], row["runs"], row["mean"], row["ci"]), ("engages", 4, 0.5, (0.25, 0.75)))
        for key, expected in (("sd", 0.288675), ("mde_k", 0.571871), ("mde_2k", 0.404374)):
            with self.subTest(key=key):
                self.assertAlmostEqual(row[key], expected, places=6)

    def test_a_metric_that_never_moves_has_a_zero_width_interval_and_nothing_divides_by_zero(self):
        row, = noise.report(records(*[{"replied": [1, 1, 0, 0]}] * 3))
        self.assertEqual((row["mean"], row["sd"], row["ci"], row["mde_k"], row["mde_2k"]), (0.5, 0.0, (0.5, 0.5), 0.0, 0.0))

    def test_the_same_records_and_seed_print_the_same_report_twice(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "tiny.jsonl"
        runs = ({"engages": [1, 0, 0, 0], "reply_chars": [12, 40, 7, 31]}, {"engages": [1, 1, 0, 1], "reply_chars": [9, 9, 80, 2]},
                {"engages": [0, 0, 0, 1], "reply_chars": [55, 3, 18, 20]}, {"engages": [1, 1, 1, 1], "reply_chars": [30, 30, 1, 6]},
                {"engages": [0, 1, 0, 0], "reply_chars": [14, 22, 41, 8]})
        path.write_text("".join(json.dumps(record) + "\n" for record in records(*runs)))

        def printed(seed):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                noise.main(["report", str(path), "--seed", seed])
            return out.getvalue()
        self.assertEqual(printed("7"), printed("7"))
        self.assertNotEqual(printed("7"), printed("8"))  # the interval is the seed's; everything else is not
        self.assertEqual(printed("7").replace("seed 7", "seed 8").splitlines()[:2], printed("8").splitlines()[:2])
        for word in ("tiny", "5 runs", "4 cases", "engages", "reply_chars", "f" * 12):
            with self.subTest(word=word):
                self.assertIn(word, printed("7"))


class FrozenTests(unittest.TestCase):
    def test_records_of_different_fixtures_are_refused_by_hash(self):
        mixed = records({"engages": [1, 0, 0, 0]}, {"engages": [1, 1, 0, 0]}) + records({"engages": [0, 0, 0, 0]},
                                                                                         fixtures="e" * 64)
        with self.assertRaisesRegex(ValueError, "fixtures_sha256") as refused:
            noise.report(mixed)
        self.assertIn("f" * 64, str(refused.exception))
        self.assertIn("e" * 64, str(refused.exception))

    def test_records_of_another_model_temperature_or_character_are_refused_too(self):
        for key, other in (("model", "other"), ("temperature", 0.4), ("character_sha256", "d" * 64), ("eval", "big")):
            mixed = records({"engages": [1, 0, 0, 0]}, {"engages": [1, 1, 0, 0]})
            mixed[1][key] = other
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                noise.report(mixed)

    def test_one_run_alone_has_no_spread_to_report(self):
        with self.assertRaisesRegex(ValueError, "2 runs"):
            noise.report(records({"engages": [1, 0, 0, 0]}))


if __name__ == "__main__":
    unittest.main()
