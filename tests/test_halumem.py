"""evals/halumem.py: a public benchmark's conversations go through a fresh kernel, on a fake model and invented people."""

import contextlib
import io
import json
import re
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from test_memory_bench import FakeOllama

from evals import halumem
from evals.fake_model import FakeModel

ROOT = Path(__file__).resolve().parents[1]
UNSURE = "I don't know that yet."


def session(start: str, said: list[tuple[str, str]], points=(), questions=None) -> dict:
    """One conversation in HaluMem's own shape."""
    return {"start_time": start, "end_time": start, "memory_points": list(points),
            "dialogue": [{"role": role, "content": text, "timestamp": start, "dialogue_turn": n}
                         for n, pair in enumerate(said) for role, text in zip(("user", "assistant"), pair, strict=True)],
            **({"questions": questions} if questions else {})}


def point(text: str, replaces=()) -> dict:
    return {"index": 1, "memory_content": text, "memory_type": "Event Memory", "memory_source": "secondary",
            "is_update": str(bool(replaces)), "original_memories": list(replaces), "importance": 0.5, "timestamp": ""}


def question(text: str, answer: str) -> dict:
    return {"question": text, "answer": answer, "evidence": [], "difficulty": "easy", "question_type": "Basic Fact Recall"}


ILSE = {"uuid": "u-1", "persona_info": "[Recorded on May 01, 2025] Name: Ilse Moreau; Gender: Female;", "sessions": [
    session("May 01, 2025, 09:00:00", [("My greyhound is called Pumpernickel.", "Lovely. Does Pumpernickel eat kale?"),
                                       ("The kettle takes ages.", "Kettles do.")],
            [point("Ilse's greyhound is called Pumpernickel")],
            [question("What is the greyhound called?", "Pumpernickel"), question("What is her sister called?", "Unknown")]),
    session("May 03, 2025, 09:00:00", [("My greyhound is now called Biscuit.", "Biscuit it is.")],
            [point("Ilse's greyhound is called Biscuit", ["Ilse's greyhound is called Pumpernickel"])])]}
BRAM = {"uuid": "u-2", "persona_info": "Name: Bram Okoye; Gender: Male;", "sessions": [
    session("Jun 01, 2025, 09:00:00", [("It rained all day.", "Rain again.")], [],
            [question("What is the greyhound called?", "Unknown")])]}


class Model:
    """A model that knows only what the kernel shows it, and counts its calls. The kernel keeps what was said."""

    def __init__(self):
        self.lines = []

    def __call__(self, shown: str, line: str) -> dict:
        self.lines.append(line)
        names = re.findall(r"greyhound is (?:now )?called (\w+)", shown + line)
        return {"reply": f"{names[-1]}." if names and "greyhound" in line else UNSURE}


class HaluMemTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.model = Path(folder.name).resolve(), Model()
        fake = FakeOllama(self.model)
        self.addCleanup(fake.close)
        self.url, self.out = fake.url, self.folder / "out"
        self.data = self.write("data.jsonl", [ILSE, BRAM])

    def write(self, name: str, users) -> Path:
        path = self.folder / name
        path.write_text("".join(json.dumps(user) + "\n" for user in users))
        return path

    def run_it(self, **given) -> list[dict]:
        with contextlib.redirect_stderr(io.StringIO()):
            halumem.run(**{"data": self.data, "out": self.out, "url": self.url, "model": "qwen3:fake", **given})
        return [json.loads(line) for line in (self.out / halumem.RESULTS).read_text().splitlines()]

    def meta(self) -> dict:
        return json.loads((self.out / halumem.META).read_text())

    def test_the_answers_are_in_the_shape_the_benchmark_s_own_evaluator_reads(self):
        ilse, bram = self.run_it()
        self.assertEqual((ilse["uuid"], ilse["user_name"], bram["user_name"]), ("u-1", "Ilse Moreau", "Bram Okoye"))
        first, second = ilse["sessions"]
        self.assertEqual(first["dialogue"], ILSE["sessions"][0]["dialogue"])
        self.assertEqual(first["extracted_memories"], ["My greyhound is called Pumpernickel.", "The kettle takes ages."])
        known, unknown = first["questions"]
        self.assertEqual((known["system_response"], unknown["system_response"]), ("Pumpernickel.", UNSURE))
        self.assertIn("My greyhound is called Pumpernickel.", known["context"])
        self.assertEqual(known["answer"], "Pumpernickel")  # the reference stays, for the judge
        # Only what is new since the session before; what is in reach is asked for each updated point, and no other.
        self.assertEqual(second["extracted_memories"], ["My greyhound is now called Biscuit."])
        self.assertIn("My greyhound is now called Biscuit.", second["memory_points"][0]["memories_from_system"])
        self.assertNotIn("memories_from_system", first["memory_points"][0])
        self.assertNotIn("questions", second)
        # Nothing of one person reaches the next.
        self.assertEqual(bram["sessions"][0]["extracted_memories"], ["It rained all day."])
        self.assertNotIn("greyhound", bram["sessions"][0]["questions"][0]["context"])
        self.assertEqual(bram["sessions"][0]["questions"][0]["system_response"], UNSURE)

    def test_the_history_is_the_dataset_s_own_words_and_the_model_answers_only_the_questions(self):
        self.run_it()
        self.assertEqual(len(self.model.lines), 3)  # three questions; no line of the history, no probe of an update
        self.assertTrue(all(halumem.ASKED.split("{")[0] in line for line in self.model.lines), self.model.lines)
        counts = self.meta()["counts"]
        self.assertEqual((counts["lines"], counts["replies_changed"], counts["unanswered"], counts["unsettled"]),
                         (4, 0, 0, 0))

    def test_a_question_is_never_remembered(self):
        """The evaluator's other systems are searched, not told: here a question is asked of a copy."""
        real, told = halumem.Typed.say.__func__, []

        def say(cls, line):
            if cls is halumem.Typed:
                told.append(line)
            return real(cls, line)
        with mock.patch.object(halumem.Typed, "say", classmethod(say)):
            ilse, bram = self.run_it()
        # The kernel that keeps the person hears only the dataset's lines; every question goes to a copy.
        self.assertEqual(told, [turn["content"] for user in (ILSE, BRAM) for s in user["sessions"]
                                for turn in s["dialogue"] if turn["role"] == "user"])
        kept = [text for user in (ilse, bram) for s in user["sessions"] for text in s["extracted_memories"]]
        self.assertFalse([text for text in kept if "sister" in text or "?" in text], kept)

    def test_a_reply_the_kernel_will_not_say_twice_ends_the_line_at_once(self):
        """The dataset sometimes repeats a reply word for word; the kernel says nothing rather than repeat itself."""
        twice = {**BRAM, "sessions": [session("Jun 01, 2025, 09:00:00", [("It rained.", "Rain again."),
                                                                          ("It rained more.", "Rain again.")])]}
        self.data, started = self.write("twice.jsonl", [twice]), time.monotonic()
        self.run_it()
        self.assertLess(time.monotonic() - started, 20)  # not the 30 s a reply is waited for
        self.assertEqual((self.meta()["counts"]["lines"], self.meta()["counts"]["unanswered"]), (2, 1))

    def test_a_stopped_run_goes_on_after_the_last_whole_person(self):
        real, seen = halumem.person, []

        def stops(user, *rest):
            seen.append(user["uuid"])
            if seen == ["u-1", "u-2"]:
                raise KeyboardInterrupt
            return real(user, *rest)
        with mock.patch.object(halumem, "person", stops):
            with self.assertRaises(KeyboardInterrupt):
                self.run_it()
            self.assertFalse(self.meta()["complete"])
            self.assertEqual([r["uuid"] for r in self.run_it()], ["u-1", "u-2"])
        self.assertEqual(seen, ["u-1", "u-2", "u-2"])
        self.assertTrue(self.meta()["complete"])

    def test_results_of_two_different_runs_are_never_mixed(self):
        self.run_it()
        other = self.write("other.jsonl", [BRAM])
        for given in ({"model": "qwen3:other"}, {"data": other}, {"limit": 1}):
            with self.subTest(given=given), self.assertRaisesRegex(ValueError, "another run"):
                self.run_it(**given)

    def test_a_limit_is_a_sample_and_says_so(self):
        only, = self.run_it(limit=1)
        self.assertEqual((only["uuid"], len(only["sessions"])), ("u-1", 1))
        self.assertTrue(self.meta()["sample"])

    def test_a_model_that_fails_stops_the_run_and_is_not_scored_as_a_wrong_answer(self):
        with self.assertRaisesRegex(RuntimeError, "model"):
            self.run_it(url="http://127.0.0.1:9")  # nothing listens there
        self.assertFalse((self.out / halumem.RESULTS).exists())

    def test_the_data_stays_out_of_the_repository(self):
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            self.run_it(data=ROOT / "evals" / "memory_bench.json")

    def test_a_turn_is_known_by_the_reply_it_asks_for_and_not_by_the_writer(self):
        """A kernel whose writer asks in another shape, or that has none, is replayed the same way."""
        def ask(form) -> dict:
            body = json.dumps({"messages": [{"role": "user", "content": "Hi"}], "options": {}, "format": form}).encode()
            with urllib.request.urlopen(urllib.request.Request(stand_in.url + "/api/chat", body)) as response:
                return json.loads(json.loads(response.readline())["message"]["content"])
        with halumem.StandIn(self.url) as stand_in:
            stand_in.scripted = "Hm."
            self.assertEqual(ask({"properties": {"reply": {"type": "string"}}}), {"reply": "Hm."})
            self.assertEqual(ask({"properties": {"lines": {"type": "array"}}, "required": ["lines"]}), {"reply": UNSURE})
            stand_in.write = lambda body: {"lines": [1]}  # and it can be answered with no model
            self.assertEqual(ask({"properties": {"lines": {"type": "array"}}}), {"lines": [1]})

    def test_the_stand_in_listens_on_this_machine_only(self):
        real = FakeModel(lambda path, body: b'{"embeddings": [[1.0]]}')
        self.addCleanup(real.close)
        with halumem.StandIn(real.url) as stand_in:
            stand_in.scripted = "Hm."
            body = json.dumps({"messages": [{"role": "user", "content": "Hi"}], "options": {},
                               "format": {"properties": {"reply": {}}}}).encode()
            with urllib.request.urlopen(urllib.request.Request(stand_in.url + "/api/chat", body)) as response:
                first = json.loads(response.readline())
            # Only a turn is scripted: a lookup by meaning still reaches the real model server.
            embed = json.dumps({"model": "e", "input": ["Hi"]}).encode()
            with urllib.request.urlopen(urllib.request.Request(stand_in.url + "/api/embed", embed)) as response:
                self.assertEqual(json.loads(response.read()), {"embeddings": [[1.0]]})
        self.assertEqual(json.loads(first["message"]["content"]), {"reply": "Hm."})
        self.assertTrue(stand_in.url.startswith("http://127.0.0.1:"))


if __name__ == "__main__":
    unittest.main()
