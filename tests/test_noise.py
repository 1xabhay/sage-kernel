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


def side(kernel: str, values: dict, **constant) -> list[dict]:
    """Invented records of one kernel, {metric: its value in each run}, every run of 4 cases that all hold the value."""
    runs = [dict(zip(values, ([v] * 4 for v in run), strict=True)) for run in zip(*values.values(), strict=True)]
    return [{**record, "kernel_sha256": kernel * 64, **constant} for record in records(*runs)]


LOW, HIGH, MIXED = (0.2, 0.3, 0.2, 0.3), (0.7, 0.8, 0.7, 0.8), (0.2, 0.8, 0.3, 0.7)


class CompareTests(unittest.TestCase):
    def verdicts(self, base, change):
        return {row["metric"]: row["verdict"] for row in noise.compare(base, change)}

    def compared(self, base, change, *flags):
        """`compare` as a person runs it, on two files: what it printed, and its exit status."""
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("base.jsonl", "change.jsonl")]
            for path, side in zip(paths, (base, change), strict=True):
                path.write_text(side if isinstance(side, str) else "".join(json.dumps(r) + "\n" for r in side))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                    self.assertRaises(SystemExit) as ended:
                noise.main(["compare", *map(str, paths), *flags])
        return out.getvalue(), ended.exception.code

    def test_a_clear_difference_is_better_or_worse_by_the_metrics_direction(self):
        names = ("read", "read/temporal", "write", "false", "false/voice", "echoes")
        base, change = side("a", dict.fromkeys(names, LOW)), side("b", dict.fromkeys(names, HIGH))
        self.assertEqual(self.verdicts(base, change), dict(zip(names, ["better"] * 3 + ["worse"] * 3, strict=True)))
        self.assertEqual(self.verdicts(change, base), dict(zip(names, ["worse"] * 3 + ["better"] * 3, strict=True)))

    def test_a_metric_with_no_known_direction_is_never_better_or_worse(self):
        # write/unmarked: keeping a line nobody marked as said to Sage is no plain gain.
        names = ("reply_chars", "write/unmarked", "invented")
        base, change = side("a", dict.fromkeys(names, LOW)), side("b", dict.fromkeys(names, HIGH))
        self.assertEqual(self.verdicts(base, change), dict.fromkeys(names, "differs, no direction"))

    def test_the_difference_its_interval_and_the_mde_match_the_hand_computed_ones(self):
        """Base 0.2, 0.3, 0.2, 0.3: mean 0.25, sd sqrt(4 * 0.05^2 / 3) = 0.057735. The change is the same, 0.5 up.
        A resample of one side is all one value 1 time in 16; the difference is 0.4 or 0.6 only when both sides are,
        1 in 256, under 2.5%, and 0.425 or less 9 times in 256, over it: the interval is 0.425 to 0.575.
        MDE: 2.801585 * 0.057735 * sqrt(2 / 4) = 0.114374."""
        row, = noise.compare(side("a", {"read": LOW}), side("b", {"read": HIGH}))
        for key, expected in (("base", 0.25), ("change", 0.75), ("diff", 0.5), ("mde", 0.114374)):
            with self.subTest(key=key):
                self.assertAlmostEqual(row[key], expected, places=6)
        self.assertAlmostEqual(row["ci"][0], 0.425)
        self.assertAlmostEqual(row["ci"][1], 0.575)

    def test_a_difference_inside_the_noise_is_no_difference_shown(self):
        self.assertEqual(self.verdicts(side("a", {"read": MIXED}), side("b", {"read": (0.3, 0.8, 0.4, 0.7)})),
                         {"read": "no difference shown"})
        # The interval misses 0, but the difference is under the MDE: luck until more runs say otherwise.
        row, = noise.compare(side("a", {"read": (0.2, 0.3, 0.4, 0.5)}), side("b", {"read": (0.4, 0.5, 0.6, 0.5)}))
        self.assertGreater(row["ci"][0], 0)
        self.assertLess(row["diff"], row["mde"])
        self.assertEqual(row["verdict"], "no difference shown")

    def test_metrics_that_never_move_compare_without_dividing_by_zero(self):
        base = side("a", {"read": [0.1] * 4, "write": [0.1] * 4})
        self.assertEqual(self.verdicts(base, side("b", {"read": [0.1] * 4, "write": [0.3] * 4})),
                         {"read": "no difference shown", "write": "better"})

    def test_only_the_cases_scored_in_every_run_of_both_sides_are_compared(self):
        base, change = side("a", {"read": LOW}), side("b", {"read": LOW})
        for record in base:  # a hard case the base was asked and the change could not be
            record["metrics"]["read"]["cases"][3] = 0.0
            record["metrics"]["read"]["value"] *= 3 / 4
        for record in change:
            record["metrics"]["read"]["cases"][3] = None
        row, = noise.compare(base, change)
        self.assertEqual((row["diff"], row["cases"], row["scored"], row["verdict"]), (0, 3, 4, "no difference shown"))
        self.assertIn("3 of 4", self.compared(base, change)[0])

    def test_what_was_not_measured_alike_is_refused(self):
        base = side("a", {"read": LOW})
        for key, other in (("fixtures_sha256", "e" * 64), ("model", "other"), ("temperature", 0.4),
                           ("character_sha256", "d" * 64), ("eval", "big")):
            with self.subTest(key=key):
                printed, status = self.compared(base, side("b", {"read": HIGH}, **{key: other}))
                self.assertEqual(status, 2)
                self.assertIn(key, printed)
        unscored = side("b", {"read": HIGH})
        for record in unscored:
            record["metrics"]["read"]["cases"] = [None] * 4
        for name, change, why in (
                ("two kernels on one side", side("b", {"read": HIGH}) + side("c", {"read": HIGH}), "kernel_sha256"),
                ("another metric", side("b", {"write": HIGH}), "write"),
                ("a run in both files", side("b", {"read": HIGH}) + base[:1], "both"),
                ("no case in common", unscored, "read"),
                ("one run", side("b", {"read": HIGH})[:1], "2 runs"), ("an empty file", "", "2 runs"),
                ("a cut line", '{"eval": "ti', "")):
            with self.subTest(name=name):
                printed, status = self.compared(base, change)
                self.assertEqual(status, 2, printed)
                self.assertIn(why, printed)

    def test_a_changed_character_file_is_compared_only_when_the_flag_says_so(self):
        base, change = side("a", {"read": LOW}), side("b", {"read": HIGH}, character_sha256="d" * 64)
        printed, status = self.compared(base, change)
        self.assertEqual(status, 2)
        self.assertIn("--character", printed)
        printed, status = self.compared(base, change, "--character")
        self.assertEqual(status, 0, printed)
        for words in (f"character {'c' * 12} -> {'d' * 12}", "The character file changed", "Better: read"):
            with self.subTest(words=words):
                self.assertIn(words, printed)
        self.assertNotIn("The character file changed", self.compared(base, side("b", {"read": HIGH}), "--character")[0])

    def test_the_character_flag_lifts_no_other_refusal(self):
        base, other = side("a", {"read": LOW}), {"character_sha256": "d" * 64}
        for key, value in (("fixtures_sha256", "e" * 64), ("model", "other"), ("temperature", 0.4), ("eval", "big")):
            with self.subTest(key=key):
                printed, status = self.compared(base, side("b", {"read": HIGH}, **other, **{key: value}), "--character")
                self.assertEqual(status, 2)
                self.assertIn(key, printed)
        mixed = side("b", {"read": HIGH}) + side("b", {"read": HIGH}, **other)
        for flags in ((), ("--character",)):  # two characters in one file: the flag is no way out, and is not offered
            for files in ((base, mixed), (mixed, base)):
                with self.subTest(flags=flags, first=files[0] is base):
                    printed, status = self.compared(*files, *flags)
                    self.assertEqual(status, 2)
                    self.assertIn("character_sha256", printed)
                    self.assertNotIn("--character", printed)

    def test_a_missing_file_is_not_comparable_rather_than_worse(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ended:
            noise.main(["compare", "nowhere/base.jsonl", "nowhere/change.jsonl"])
        self.assertEqual(ended.exception.code, 2)

    def test_the_exit_status_is_0_unless_something_is_worse(self):
        base = side("a", {"read": LOW, "false": LOW})
        for change, expected in (({"read": HIGH, "false": LOW}, 0), ({"read": LOW, "false": LOW}, 0),
                                 ({"read": HIGH, "false": HIGH}, 1)):
            with self.subTest(change=change):
                self.assertEqual(self.compared(base, side("b", change))[1], expected)

    def test_too_few_runs_conclude_nothing_however_far_apart(self):
        printed, status = self.compared(side("a", {"read": LOW}), [*side("b", {"read": HIGH})[:3]])
        self.assertEqual(status, 2)
        self.assertIn("Too few runs to conclude anything", printed)
        self.assertNotRegex(printed, r"(?i)better|worse")

    def test_it_prints_both_kernels_and_never_calls_no_difference_a_pass(self):
        base, change = side("a", {"read": MIXED}), side("b", {"read": MIXED})
        printed, _ = self.compared(base, change)
        for words in ("a" * 12, "b" * 12, "no difference shown", "not a pass"):
            with self.subTest(words=words):
                self.assertIn(words, printed)
        self.assertEqual(printed, self.compared(base, change)[0])  # seeded
        self.assertNotEqual(printed, self.compared(base, change, "--seed", "8")[0])


if __name__ == "__main__":
    unittest.main()
