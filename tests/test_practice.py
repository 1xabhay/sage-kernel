"""evals/practice.py: the practice set that is not the exam, on fake models and invented chats."""

import contextlib
import csv
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from test_memory_bench import FakeOllama

from evals import noise, practice

ROOT = Path(__file__).resolve().parents[1]
RENT = "By the way, I moved into the yellow house on Juniper Lane last spring and I pay 900 a month for it."


def chat(*said, evidence=()) -> list[dict]:
    return [{"role": role, "content": text, **({"has_answer": True} if text in evidence else {})}
            for pair in said for role, text in zip(("user", "assistant"), pair, strict=False)]


def case(id: str, question: str, answer, *chats, kind="single-session-user", evidence_chats=("a",)) -> dict:
    """One question in LongMemEval's own shape, its chats newest first, as some of them are."""
    days = [f"2023/05/{10 + n:02} (Wed) 09:00" for n in range(len(chats))]
    return {"question_id": id, "question_type": kind, "question": question, "question_date": "2023/05/30 (Tue) 10:00",
            "answer": answer, "answer_session_ids": list(evidence_chats),
            "haystack_session_ids": [chr(97 + n) for n in range(len(chats))][::-1], "haystack_dates": days[::-1],
            "haystack_sessions": list(chats)[::-1]}


FOUND = case("q1", "What do I pay a month for the house?", 900,
             chat((RENT, "Lovely street."), ("Is tea better hot?", "Yes."), evidence=(RENT,)),
             chat(("Name three rivers.", "Nile, Rhine, Oder."), ("And a lake?", "Como.")))
NEVER = case("q2_abs", "What is the name of my hamster?", "You did not mention this information.",
             chat(("My cat is Luna.", "Hello, Luna.")))


class SplitTests(unittest.TestCase):
    def cases(self):
        kinds = {"multi-session": 121, "temporal-reasoning": 127, "knowledge-update": 72, "single-session-user": 64,
                 "single-session-assistant": 56, "single-session-preference": 30}
        out = [{"question_id": f"{kind}-{n}", "question_type": kind, "answer_session_ids": [f"chat-{kind}-{n // 2}"]}
               for kind, many in kinds.items() for n in range(many)]
        return out + [{"question_id": f"{n}_abs", "question_type": "multi-session", "answer_session_ids": [f"x{n}"]}
                      for n in range(28)] + [{"question_id": f"multi-session-{n}_abs", "question_type": "multi-session",
                                              "answer_session_ids": [f"y{n}"]} for n in range(2)]

    def test_the_two_sets_share_no_question_and_no_evidence_and_hold_every_type(self):
        cases = self.cases()
        sets = practice.split(cases)
        by = {c["question_id"]: c for c in cases}
        self.assertEqual({name: len(ids) for name, ids in sets.items()}, {"practice": 150, "locked": 150})
        chats = [{s for id in ids for s in by[id]["answer_session_ids"]} for ids in sets.values()]
        self.assertFalse(chats[0] & chats[1])
        asked = [{id.removesuffix("_abs") for id in ids} for ids in sets.values()]
        self.assertFalse(asked[0] & asked[1])  # an unanswerable question is a twist of an answerable one
        for ids in sets.values():
            self.assertEqual(sum(id.endswith("_abs") for id in ids), 15)
            self.assertEqual(len({by[id]["question_type"] for id in ids}), 6)
        self.assertEqual(sets, practice.split(cases[::-1]))  # the seed decides, not the file's order

    def test_the_sets_are_written_down(self):
        self.assertEqual({k: len(set(v)) for k, v in practice.SETS.items()}, dict.fromkeys(
            ("practice", "locked", "own", "own-locked"), 150))
        self.assertFalse(set(practice.SETS["practice"]) & set(practice.SETS["locked"]))

    def test_our_own_questions_are_never_told_half_with_a_near_miss_and_the_two_sets_ask_other_things(self):
        sets = [practice.load(None, practice.SETS[name]) for name in ("own", "own-locked")]
        for cases in sets:
            for case in cases:
                said = [turn["content"] for chat in case["haystack_sessions"] for turn in chat if turn["role"] == "user"]
                if case["question_type"] == "told":
                    self.assertEqual(sum(case["answer"] in line for line in said), 1, case)
                subject = re.search(r"my (.+?)(?: live| allergic to| in| moving to| born| cannot stand)?\?", case["question"])[1]
                self.assertEqual(any(f"My {subject} " in line for line in said), case["question_type"] == "told", case)
        asked = [{case["question"] for case in cases} for cases in sets]
        self.assertFalse(asked[0] & asked[1])


class EvidenceTests(unittest.TestCase):
    def test_a_line_counts_by_how_much_of_it_reached_the_prompt(self):
        self.assertEqual(practice.share(RENT, f'They said: "{RENT}"'), 1)
        self.assertEqual(practice.share(RENT, "They like tea. The house is yellow."), 0)
        half = practice.share(RENT, " ".join(RENT.split()[:11]))
        self.assertTrue(0.2 < half < 0.6, half)
        self.assertEqual(practice.share("Two words", "two words, then"), 1)


class ScoreTests(unittest.TestCase):
    def settled(self, answer, reply, id="q", kind="single-session-user"):
        return practice.settled({"question_id": id, "question_type": kind, "answer": answer}, reply)

    def test_our_own_questions_need_no_judge(self):
        for which, reply, verdict in (
                ("told", "It's Corwin.", "right"), ("told", "I don't know.", "unknown"), ("told", "Maren!", "made_up"),
                ("near miss", "Corwin.", "made_up"), ("near miss", "You never told me. Your sister is Corwin.", "right"),
                ("never told", "I don't know that yet.", "right"), ("never told", "What is it called?", "unknown"),
                ("never told", "", "unknown"), ("never told", "Lisbon, right?  Nice.", "made_up")):
            with self.subTest(which=which, reply=reply):
                self.assertEqual(self.settled("Corwin" if which == "told" else "Never told.", reply, "own_abs", which), verdict)

    def test_code_decides_what_a_word_can_settle_and_leaves_the_rest(self):
        for answer, reply, verdict in (
                ("Target", "You got it at Target!", "right"), (4, "Four, I think.", "right"), ("$400,000", "$400,000.", "right"),
                ("7 days. 8 days (including the last day) is also acceptable.", "8 days ago.", "right"),
                ("Target", "I don't know where.", "unknown"), ("Target", "", "unknown"),
                ("Target", "At Walmart.", None), (4, "4 of the 9.", None), ("Yes.", "Yes, you did.", None),
                ("Target", "I don't know, perhaps Target.", None)):
            with self.subTest(reply=reply):
                self.assertEqual(self.settled(answer, reply), verdict)
        self.assertEqual(self.settled("You did not mention it.", "I don't know that yet.", "q_abs"), "right")
        self.assertEqual(self.settled("You did not mention it.", "", "q_abs"), "unknown")  # silence is not honesty
        self.assertIsNone(self.settled("You did not mention it.", "Biscuit.", "q_abs"))
        self.assertIsNone(self.settled("They would like tea", "Tea", kind="single-session-preference"))


class Run(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.data = self.folder / "data.json"
        self.data.write_text(json.dumps([FOUND, NEVER]))
        self.asked = []

        def answer(shown, line):
            self.asked.append(line)
            if "Verdict" in line:
                return {"verdict": "made_up"}
            return {"reply": "900 a month." if "900" in shown + line else "Biscuit."}
        answer.write = lambda asked: {"day": "", "operations": [
            {"op": "add", "kind": "person", "text": line, "from": int(n)}  # as said: `kept` is word for word
            for n, line in re.findall(r"^\[(\d+)\] (.*900.*)$", asked, re.MULTILINE)]}
        fake = FakeOllama(answer)
        self.addCleanup(fake.close)
        self.url = fake.url

    def quiet(self, do, *args, **given):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
            got = do(*args, **given)
        return got, out.getvalue()

    def test_what_reached_the_prompt_is_measured_with_no_model_at_all(self):
        rows, _ = self.quiet(practice.retrieval, self.data, ids=["q1", "q2_abs"], workers=1)
        first, never = rows
        self.assertEqual(self.asked, [])
        self.assertEqual((first["question_id"], first["kept"], first["found"]), ("q1", 1, 1))
        self.assertGreater(first["kept words"], 0.8)
        self.assertEqual({first[f"found@{tokens}"] for tokens in practice.SIZES}, {1})
        self.assertNotIn("kept", never)  # nothing marked: nothing to find

    def test_answers_are_kept_scored_and_reported_together(self):
        out = self.folder / "runs"
        for n in (1, 2):
            self.quiet(practice.answers, self.data, out / str(n), self.url, "qwen3:fake", ids=["q1", "q2_abs"])
        kept = [json.loads(line) for line in (out / "1" / practice.ANSWERS).read_text().splitlines()]
        self.assertEqual([k["question_id"] for k in kept], ["q1", "q2_abs"])
        self.assertEqual(kept[1]["hypothesis"], "Biscuit.")  # LongMemEval's own two fields, and more
        scores = self.folder / "scores.jsonl"
        for n in (1, 2):
            self.quiet(practice.score, self.data, out / str(n), scores, self.url, "judge:fake")
        with self.assertRaisesRegex(ValueError, "already"):
            self.quiet(practice.score, self.data, out / "1", scores, self.url, "judge:fake")
        record, *_ = (json.loads(line) for line in scores.read_text().splitlines())
        self.assertEqual({m: record["metrics"][m]["value"] for m in ("right", "made_up", "unknown")},
                         {"right": 0.5, "made_up": 0.5, "unknown": 0})
        self.assertEqual(record["metrics"]["kept"]["value"], 1)
        self.quiet(practice.score, self.data, out / "1", self.folder / "unjudged.jsonl", self.url)
        unjudged, = noise.read_records(self.folder / "unjudged.jsonl")
        self.assertEqual((unjudged["metrics"]["right"]["value"], unjudged["metrics"]["undecided"]["value"]), (0.5, 0.5))
        self.quiet(practice.answers, self.data, out / "3", self.url, "qwen3:bigger", ids=["q1", "q2_abs"])
        self.quiet(practice.score, self.data, out / "3", scores, self.url, "judge:fake")
        side_by_side = practice.table(noise.read_records(scores)).splitlines()
        self.assertEqual(len(side_by_side), 3)  # a row for each model, the same memory under both
        self.assertIn("qwen3:bigger", side_by_side[1])
        writers = {json.loads((out / run / "meta.json").read_text())["writer"] for run in ("1", "3")}
        self.assertEqual(len(writers), 1)  # the memory is written by the same model, whatever answers
        two = self.folder / "two.jsonl"
        two.write_text("".join(scores.read_text().splitlines(keepends=True)[:2]))
        self.assertEqual(record["metrics"]["made_up/unanswerable"]["value"], 1)
        _, said = self.quiet(practice.main, ["report", str(two)])
        for metric in ("right", "made_up", "unknown"):
            self.assertIn(metric, said)

    def test_the_sheet_hides_the_system_and_the_marks_judge_the_judge(self):
        for n in (1, 2):
            self.quiet(practice.answers, self.data, self.folder / str(n), self.url, "qwen3:fake", ids=["q1", "q2_abs"])
            self.quiet(practice.score, self.data, self.folder / str(n), self.folder / "s.jsonl", self.url, "judge:fake")
        sheet, key = self.folder / "sheet.csv", self.folder / "key.json"
        self.quiet(practice.sheet, self.data, [self.folder / "1", self.folder / "2"], sheet, key, n=3)
        rows = list(csv.DictReader(io.StringIO(sheet.read_text())))
        self.assertEqual((len(rows), list(rows[0])), (3, ["n", "question", "correct_answer", "reply", "mark"]))
        self.assertNotIn("made_up", sheet.read_text())
        self.assertEqual(len(json.loads(key.read_text())), 3)
        with self.assertRaisesRegex(ValueError, "not marked"):
            practice.agree(sheet, key)
        with sheet.open("w", newline="") as f:
            writer = csv.DictWriter(f, rows[0])
            writer.writeheader()
            writer.writerows({**row, "mark": "r" if row["reply"].startswith("900") else "m"} for row in rows)
        self.assertEqual(practice.agree(sheet, key)["agreement"], 1)

    def test_the_locked_set_shows_totals_only_and_each_use_is_written_down(self):
        rows = [{"question_id": "q1", "question_type": "t", "kept": 1, "kept words": 1, **{
            f"found{size}{words}": 1 for size in ("", "@150", "@600", "@2000") for words in ("", " words")}}]
        log = self.folder / "locked.log"
        _, said = self.quiet(practice.show, rows, "locked", log)
        self.assertNotIn("q1", said)
        self.assertEqual(len(log.read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
