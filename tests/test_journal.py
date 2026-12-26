"""The SQLite journal and checkpoint: what the kernel keeps across a crash."""

import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from sage import policy
from sage.journal import Journal
from sage.kernel import Kernel
from sage.policy import Companion, Row

# A checkpoint as a kernel before lanes, acts and input wrote it (it still kept `repeat`), with one fact.
EARLIER = {"turn": {"turn_id": "r1", "source": "reachy", "status": "completed", "text": "", "timing": {}},
           "open": [], "facts": ["Their name is Juno."], "exchanges": [
               {"user": "My name is Juno.", "reply": "Hi Juno!", "reply_sequence": 2, "repeat": False, "calls": []}]}

# As main's kernel wrote it on 2026-12-19 (e159d5f, after "same utterance"): flat facts, the model's own
# `remember` as a call, each exchange's `output`, and what each lane last heard (`said`, `said_at`).
_HEARD = {"medium": "speech", "confidence": 0.9, "when": "Saturday, December 19, 2026, 3:13 PM, afternoon, winter"}
RELEASED = {
    "turn": {"turn_id": "m1", "source": "mac", "status": "completed", "text": "", "timing": {}, "input": _HEARD,
             "said": "hello there my friend", "said_at": 500.0},
    "exchanges": [
        {"user": "My name is Juno.", "reply": "Hi Juno!", "reply_sequence": 5, "device": "reachy",
         "calls": [{"name": "remember", "input": "Their name is Juno.", "sequence": None, "outcome": "", "done": ""}],
         "interrupted": False, "input": _HEARD, "acts": [],
         "output": '{"reply": "Hi Juno!", "remember": "Their name is Juno."}'},
        {"user": "Hello there my friend.", "reply": "Hello from here.", "reply_sequence": 14, "calls": [],
         "device": "mac", "interrupted": False, "input": _HEARD, "acts": [], "output": '{"reply": "Hello from here."}'}],
    "open": [{"sequence": 14, "target": "mac", "turn_id": "m1", "kind": "reply", "deadline": 530.0}],
    "quiet_until": None, "facts": ["Their name is Juno.", "They like tea."], "topic": "", "notes": [],
    "notes_idle": 3, "acts": [],
    "lanes": [{"turn_id": "r2", "source": "reachy", "status": "completed", "text": "", "timing": {}, "input": _HEARD,
               "said": "i like tea a lot", "said_at": 499.0}]}


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "kernel.sqlite3"

    def test_rows_and_state_survive_a_reopen_and_sequence_only_grows(self):
        journal = Journal(self.path)
        state, rows = policy.submit(Companion(), "reachy", "r1", "Hi", {}, seen=False)
        journal.append(rows + (Row("reply", "kernel", "r1", {"text": "Hello."}, target="reachy"),), state, 100.0)
        again = Journal(self.path)
        self.assertEqual((again.head, again.state), (2, state))
        self.assertTrue(again.seen("reachy", "r1"))
        self.assertFalse(again.seen("mock", "r1"))
        self.assertEqual(again.effect(2), {"sequence": 2, "kind": "reply", "target": "reachy", "turn_id": "r1"})
        self.assertIsNone(again.effect(1))  # an event is not a delivered effect
        self.assertEqual(again.reply_of("reachy", "r1"), again.effect(2))
        self.assertIsNone(again.reply_of("mock", "r1"))
        self.assertEqual(again.deliveries("reachy", 0, 2, 110.0, 10),  # fresh for 10 s by the kernel's clock
                         [{"sequence": 2, "kind": "reply", "turn_id": "r1", "text": "Hello.", "stale": False}])
        self.assertEqual(again.deliveries("reachy", 0, 2, 110.01, 10)[0]["stale"], True)
        self.assertEqual(again.deliveries("mock", 0, 2, 105.0, 10), [])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_a_step_commits_whole_or_not_at_all(self):
        journal = Journal(self.path)
        rows = (Row("decided", "kernel", "r1"), Row("completed", None, "r1"))  # the second insert fails
        with self.assertRaises(sqlite3.IntegrityError):
            journal.append(rows, Companion(), 100.0)
        again = Journal(self.path)
        self.assertEqual((journal.head, again.head, again.state), (0, 0, Companion()))


class EarlierJournal(unittest.TestCase):
    """A journal written by an earlier kernel opens unchanged under per-device lanes. SAGE_COMPAT_JOURNAL names a
    backup of a real one to check instead of the written one: it is copied, never opened in place, and holds
    private conversation, so only counts and invariants are asserted and none of its content is printed."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "kernel.sqlite3"
        if source := os.environ.get("SAGE_COMPAT_JOURNAL"):
            for end in ("", "-wal", "-shm"):  # the WAL holds the latest commits
                if Path(source + end).exists():
                    shutil.copyfile(source + end, str(self.path) + end)
            return
        Journal(self.path)  # the tables; the rows and the checkpoint are the earlier kernel's
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("INSERT INTO journal VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (1, "submitted", "reachy", None, "r1", '{"text": "My name is Juno.", "timing": {}}', 100.0),
                (2, "reply", "kernel", "reachy", "r1", '{"text": "Hi Juno!"}', 101.0),
                (3, "completed", "kernel", None, "r1", "{}", 101.0)])
            connection.execute("INSERT INTO checkpoint VALUES (1, ?)", (json.dumps(EARLIER),))

    def test_what_is_learned_after_an_upgrade_joins_what_was_known(self):
        """0.4.0 to 0.5.0: flat facts become records, in the same words. The old journal's lines, which carry no mark, are
        not read into memory, and the next conversation is kept beside what was known, across a restart."""
        journal, now = Journal(self.path), [1_800_000_000.0]
        known = [fact["text"] for fact in journal.state.facts]
        kernel = Kernel(journal, lambda prompt, heard: json.dumps({"reply": "A fine colour."}), clock=lambda: now[0])
        kernel.hello("reachy", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}})
        heard = {"medium": "speech", "confidence": 0.9}
        for turn_id, text in (("u1", "I bought a red bicycle today."), ("u2", "The rain stopped at noon.")):
            kernel.event("reachy", {"kind": "submitted", "turn_id": turn_id, "text": text, "input": heard}, True, "owner")
            deadline = time.monotonic() + 5
            while policy.lane(kernel.state, "reachy").status == "active" and time.monotonic() < deadline:
                time.sleep(0.01)
            now[0] += 86400  # the next line opens a new conversation, and the last one is remembered
        kept = [fact["text"] for fact in Journal(self.path).state.facts]  # what the next start reads
        self.assertTrue(kept == [*known, "I bought a red bicycle today."])  # assertEqual would print a real journal's

    def rows(self, through):
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("SELECT * FROM journal WHERE sequence <= ? ORDER BY sequence",
                                      (through,)).fetchall()

    def system(self, state, device):
        return policy.compile_prompt(policy.focus(state, device), device, {"senses": ("speech",), "tools": ()}).system

    def test_identity_facts_and_old_rows_survive_a_second_body_s_turn(self):
        journal = Journal(self.path)
        old, head = journal.state, journal.head
        old_rows = self.rows(head)
        self.assertGreater(len(old_rows), 0)
        self.assertGreater(len(old.facts), 0, "a journal with no facts proves little")
        self.assertEqual(policy.decode(json.loads(json.dumps(policy.encode(old)))), old)
        device = old.turn.source or next((x.device for x in reversed(old.exchanges) if x.device), "reachy")
        before = self.system(old, device)
        self.assertIn("You are Sage", before)
        self.assertTrue(all(fact["text"] in before for fact in old.facts))

        kernel = Kernel(journal, lambda prompt, heard: json.dumps({"reply": "Hello from the phone."}))
        kernel.hello("phone", {"protocols": [1], "manifest": {"senses": [], "tools": []}})
        kernel.event("phone", {"kind": "submitted", "turn_id": "compat-p1", "text": "Hi", "input": {"medium": "text"}})
        deadline = time.monotonic() + 5
        while policy.lane(kernel.state, "phone").status == "active" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(policy.lane(kernel.state, "phone").status, "completed")

        again = Journal(self.path).state  # what the next start reads
        self.assertEqual(self.rows(head), old_rows)  # appended to, never rewritten
        self.assertEqual(again.facts, old.facts)
        self.assertEqual(self.system(again, device), before)  # identity and facts, byte for byte
        self.assertEqual(policy.lane(again, device).turn_id, old.turn.turn_id)
        self.assertEqual(again.exchanges[-1].device, "phone")
        self.assertIn(policy.lane(again, device).status, {old.turn.status, "unknown"})

    def test_a_checkpoint_of_the_released_kernel_reads_with_every_fact_and_no_conversation_owed(self):
        """The live journal is main's: its checkpoint must open as it is, with nothing of it lost or re-read."""
        if os.environ.get("SAGE_COMPAT_JOURNAL"):
            self.skipTest("the written checkpoint only")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("INSERT OR REPLACE INTO checkpoint VALUES (1, ?)", (json.dumps(RELEASED),))
        state = Journal(self.path).state
        self.assertEqual([(r["who"], r["kind"], r["text"]) for r in state.facts],
                         [("owner", "person", "Their name is Juno."), ("owner", "person", "They like tea.")])
        self.assertEqual([x.user for x in state.exchanges], ["My name is Juno.", "Hello there my friend."])
        self.assertEqual((state.turn.said, policy.lane(state, "reachy").said_at), ("hello there my friend", 499.0))
        # No conversation is open and none waits to be remembered: lines from before the marks never are.
        self.assertEqual((state.spoke_at, state.said, state.due, state.cursor), (None, 0, 0, 0))
        self.assertEqual(policy.memorable({"text": "My name is Juno.", "timing": {}}), "")
        self.assertEqual(policy.decode(json.loads(json.dumps(policy.encode(state)))), state)
        for fact in RELEASED["facts"]:
            self.assertIn(fact, self.system(state, "reachy"))


if __name__ == "__main__":
    unittest.main()
