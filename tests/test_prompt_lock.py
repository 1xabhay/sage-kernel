"""The prompt lock (preregistered §37): the exact model requests of the whole layer, hashed, so a model guard runs
only when what the model sees has changed. One story of the bench, against a fake model; no model is run."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evals import prompt_lock
from sage import character

ONE = 1  # stories of the bench: enough to show the lock moves, short enough for every commit


def run(*args, lock, env=None) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.dict("os.environ", env or {}), contextlib.redirect_stdout(out):
        code = prompt_lock.main([*args, "--lock", str(lock), "--stories", str(ONE)])
    return code, out.getvalue()


class PromptLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.lock = cls.folder / "prompts.lock"
        cls.code, _ = run("write", lock=cls.lock)

    def test_a_write_holds_the_model_and_a_sha256_per_request(self):
        self.assertEqual(self.code, 0)
        head, *lines = self.lock.read_text().splitlines()
        self.assertEqual(head, f"model {prompt_lock.MODEL}")
        self.assertGreater(len(lines), 5)
        for line in lines:
            _, digest = line.split(" ")
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(len({line.split(" ")[0] for line in lines}), len(lines))

    def test_pass_3_two_writes_on_one_commit_are_identical(self):
        again = self.folder / "again.lock"
        run("write", lock=again)
        self.assertEqual(again.read_text(), self.lock.read_text())

    def test_pass_2_one_word_in_the_character_changes_requests_and_reverting_changes_none(self):
        changed = json.loads(character.DEFAULT.read_text())
        self.assertIn("curious", changed["prompt"]["persona"])
        changed["prompt"]["persona"] = changed["prompt"]["persona"].replace("curious", "inquisitive", 1)
        other = self.folder / "character.json"
        other.write_text(json.dumps(changed))
        code, said = run("check", lock=self.lock, env={"SAGE_CHARACTER": str(other)})
        self.assertEqual(code, 1)
        self.assertRegex(said, r"changed [1-9]\d*")
        code, said = run("check", lock=self.lock)
        self.assertEqual(code, 0)
        self.assertIn("changed 0", said)

    def test_check_names_the_changed_added_and_removed_requests_and_exits_1(self):
        head, first, second, *rest = self.lock.read_text().splitlines()
        edited = self.folder / "edited.lock"
        edited.write_text("\n".join([head, first.split(" ")[0] + " " + "0" * 64, *rest, "gone-0 " + "1" * 64]) + "\n")
        code, said = run("check", lock=edited)
        self.assertEqual(code, 1)
        self.assertIn(f"changed 1: {first.split(' ')[0]}", said)
        self.assertIn(f"added 1: {second.split(' ')[0]}", said)
        self.assertIn("removed 1: gone-0", said)

    def test_check_without_a_lock_exits_1(self):
        code, said = run("check", lock=self.folder / "none.lock")
        self.assertEqual(code, 1)
        self.assertIn("no lock", said)

    def test_the_whole_body_is_hashed_but_keep_alive_stream_and_timings(self):
        body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "format": {}, "options": {"seed": 1}}
        noisy = {**body, "keep_alive": -1, "stream": True, "timings": {"total": 3}}
        self.assertEqual(prompt_lock.digest(noisy), prompt_lock.digest(body))
        for more in ({"options": {"seed": 2}}, {"tools": []}, {"think": False}):
            self.assertNotEqual(prompt_lock.digest({**body, **more}), prompt_lock.digest(body))

    def test_meaning_recall_is_locked_too(self):
        self.assertTrue(any("/embed-" in line for line in self.lock.read_text().splitlines()))


if __name__ == "__main__":
    unittest.main()
