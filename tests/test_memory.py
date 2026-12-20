"""Memory, written after the conversation (design 3-memory, 2026-11-21): a conversation ends, a writer reads the
lines that were said to Sage and picks the ones to keep, the kernel stores those word for word, and the next
conversation starts from a short block of what is remembered. The writer is a model call; here it is always a scripted one. Every line is
invented, and every journal is a throwaway one."""

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from sage import manifest, policy
from sage.__main__ import memory
from sage.adapters import model
from sage.journal import Journal
from sage.kernel import Abandoned, Kernel
from sage.policy import Companion

ROOT = Path(__file__).resolve().parents[1]
VOICE = {"senses": ["speech"], "tools": []}
BODY = {"senses": ("speech",), "tools": ()}
SURE = {"medium": "speech", "confidence": 0.95}


def record(id, text, who="owner", kind="person", at=1.0, source=None, **more):
    """A record in a kernel's own wording: what earlier kernels wrote, and what the owner types."""
    return {"id": id, "who": who, "kind": kind, "text": text, "at": at, "from": source, **more}


def quoted(id, text, **more):
    """A record of a line as it was said."""
    return record(id, text, **more, quote=True)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def until(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def cited(prompt, text) -> int:
    """The number the writer's prompt gives the line `text`."""
    return int(re.search(r"\[(\d+)\] " + re.escape(text), prompt.context[-1]["content"])[1])


class Home(unittest.TestCase):
    """A kernel on a throwaway journal, a clock the test moves, a scripted model and a scripted writer."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.clock, self.asked, self.wrote, self.n = Clock(), [], [], 0
        self.writes = lambda prompt: {"operations": []}  # what the writer answers; a test sets its own

    def kernel(self, **options):
        def decide(prompt, heard):
            self.asked.append(prompt)
            return json.dumps({"reply": f"Reply {len(self.asked)}."})

        def write(prompt, heard):
            self.wrote.append(prompt)
            answer = json.dumps(self.writes(prompt))
            heard(answer)
            return answer
        kernel = Kernel(Journal(self.dir / "kernel.sqlite3"), decide, clock=self.clock, **{"write": write, **options})
        kernel.hello("reachy", {"protocols": [1], "manifest": VOICE})
        return kernel

    def say(self, kernel, text, speaker="owner", addressed=True, input=SURE):
        """Reachy hears `text`; its turn's reply, once the turn is over."""
        self.n += 1
        kernel.buckets.clear()  # forty lines in a second are a test's, not a flood
        kernel.event("reachy", {"kind": "submitted", "turn_id": f"t{self.n}", "text": text, "input": input},
                     addressed=addressed, speaker=speaker)
        until(lambda: policy.lane(kernel.state, "reachy").status != "active")
        return next((e["text"] for e in kernel.effects("reachy", 0, 0, 0)["effects"]
                     if e["kind"] == "reply" and e["turn_id"] == f"t{self.n}"), "")

    def later(self, kernel, seconds=policy.SESSION_IDLE_S + 1):
        """`seconds` pass with nothing said, and the kernel's own clock ticks once; the writer, if owed, is done."""
        self.clock.now += seconds
        kernel.tick()
        until(lambda: not kernel.writing)

    def rows(self, kernel, kind):
        with closing(sqlite3.connect(kernel.journal.path)) as connection:
            return [(source, json.loads(body)) for source, body in connection.execute(
                "SELECT source, body FROM journal WHERE kind = ? ORDER BY sequence", (kind,))]

    def texts(self, kernel):
        return [r["text"] for r in kernel.state.facts]

    def sequence(self, kernel, text) -> int:
        with closing(sqlite3.connect(kernel.journal.path)) as connection:
            return next(sequence for sequence, body in connection.execute(
                "SELECT sequence, body FROM journal WHERE kind = 'submitted'") if json.loads(body)["text"] == text)


class NotTheSmallBrainsJob(unittest.TestCase):
    def test_remember_and_forget_are_gone_from_the_answer_s_schema_the_prompt_and_the_examples(self):
        self.assertEqual(list(manifest.format_schema(())["properties"]), ["reply"])
        state = policy.submit(Companion(), "reachy", "r1", "My name is Wren.", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        self.assertNotIn('"remember"', prompt.system)
        self.assertNotIn('"forget"', prompt.system)

    def test_a_model_that_still_answers_remember_writes_nothing(self):
        state = policy.submit(Companion(), "reachy", "r1", "My name is Wren.", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        state, rows = policy.decided(state, "r1", prompt, json.dumps({"reply": "Hi Wren!", "remember": "Wren."}), (), 2, 1.0)
        self.assertEqual(state.facts, ())
        self.assertNotIn("remember", [row.kind for row in rows])


# A checkpoint as a kernel before records wrote it: a fact was its text.
OLD = {"turn": {"turn_id": "r1", "source": "reachy", "status": "completed", "text": "", "timing": {}}, "open": [],
       "exchanges": [], "facts": ["Their name is Juno.", "Likes oolong tea."]}


class OldCheckpoints(unittest.TestCase):

    def test_the_facts_of_an_earlier_kernel_load_as_records_every_one_and_stay_in_the_prompt(self):
        state = policy.decode(OLD)
        self.assertEqual([(r["id"], r["text"], r["from"]) for r in state.facts],
                         [(1, "Their name is Juno.", None), (2, "Likes oolong tea.", None)])
        self.assertTrue(all(r["who"] == "owner" for r in state.facts))  # only the person's own lines were kept then
        self.assertEqual(policy.decode(json.loads(json.dumps(policy.encode(state)))), state)
        system = policy.compile_prompt(policy.focus(state, "reachy"), "reachy", BODY).system
        self.assertIn("- Their name is Juno.", system)
        self.assertIn("- Likes oolong tea.", system)
        self.assertNotIn(policy.UNPLACED, system)

    def test_an_earlier_journal_opens_and_its_facts_survive_the_kernel_s_next_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kernel.sqlite3"
            Journal(path)
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("INSERT INTO checkpoint VALUES (1, ?)", (json.dumps(OLD),))
            kernel = Kernel(Journal(path), lambda prompt, heard: "{}")  # its start commits a row
            self.assertEqual([r["text"] for r in Journal(path).state.facts], OLD["facts"])
            self.assertEqual(kernel.state.facts, Journal(path).state.facts)

    def test_a_full_earlier_memory_loads_whole_and_every_fact_can_still_reach_a_prompt(self):
        old = [f"Keeps bees in hive {n}." for n in range(1, 20)] + ["Their name is Juno."]  # 20: the earlier cap
        state = policy.decode({**OLD, "facts": old})
        self.assertEqual([r["text"] for r in state.facts], old)
        self.assertEqual(policy.decode(json.loads(json.dumps(policy.encode(state)))), state)
        for line, text in (("What is my name?", "Their name is Juno."), ("How is hive 3?", "Keeps bees in hive 3.")):
            asked = policy.submit(policy.focus(state, "reachy"), "reachy", "r2", line, {}, False)[0]
            prompt = policy.compile_prompt(asked, "reachy", BODY)
            self.assertIn(text, prompt.system + prompt.context[-1]["content"], line)


class Conversations(Home):
    def test_five_minutes_with_nothing_said_to_it_ends_the_conversation_and_empties_the_window(self):
        kernel = self.kernel()
        self.say(kernel, "My sister visits on Friday.")
        self.say(kernel, "She is bringing the dog.")
        self.later(kernel, policy.SESSION_IDLE_S - 1)
        self.assertEqual(len(kernel.state.exchanges), 2)  # not yet
        self.later(kernel, 2)
        self.assertEqual(kernel.state.exchanges, ())
        self.assertEqual(self.rows(kernel, "session"), [("kernel", {"turns": 2, "reason": "idle"})])
        self.say(kernel, "Good morning.")
        self.assertNotIn("sister", json.dumps(self.asked[-1].context))  # from memory, not from yesterday's lines

    def test_a_line_not_said_to_it_neither_opens_a_conversation_nor_keeps_one_open(self):
        kernel = self.kernel()
        self.say(kernel, "And now the weather.", addressed=False, speaker="unknown")
        self.assertIsNone(kernel.state.spoke_at)
        self.say(kernel, "Hello Sage.")
        self.clock.now += policy.SESSION_IDLE_S - 10
        self.say(kernel, "Rain is coming in from the west.", addressed=False, speaker="unknown")
        self.later(kernel, 20)  # 5 minutes after the line said to it, 20 s after the TV's
        self.assertEqual(len(self.rows(kernel, "session")), 1)

    def test_a_line_said_after_the_quiet_starts_a_new_conversation_even_if_no_tick_ran(self):
        kernel = self.kernel()
        self.say(kernel, "Hello Sage.")
        self.clock.now += policy.SESSION_IDLE_S + 1
        self.say(kernel, "Are you there?")
        self.assertEqual((len(self.rows(kernel, "session")), kernel.state.said, len(kernel.state.exchanges)), (1, 1, 1))

    def test_a_long_conversation_is_closed_at_forty_lines_and_goes_on_with_its_last_exchanges(self):
        kernel = self.kernel()
        for n in range(policy.SESSION_TURNS + 1):
            self.say(kernel, f"Thing number {n} about my garden.")
        self.assertEqual(self.rows(kernel, "session"), [("kernel", {"turns": policy.SESSION_TURNS, "reason": "cap"})])
        self.assertEqual(kernel.state.said, 1)
        self.assertTrue(1 <= len(kernel.state.exchanges) <= policy.KEPT + 1)
        self.assertEqual(self.wrote, [])  # mid-conversation nobody is kept waiting for a writer

    def test_a_typed_line_is_said_to_it(self):
        kernel = self.kernel()
        self.say(kernel, "My name is Wren.", addressed=False, speaker="unknown", input={"medium": "text"})
        self.assertEqual(kernel.state.said, 1)

    def test_the_idle_time_is_a_setting(self):
        kernel = self.kernel(idle_s=30)
        self.say(kernel, "Hello Sage.")
        self.later(kernel, 31)
        self.assertEqual(len(self.rows(kernel, "session")), 1)


class TheWriter(Home):
    def test_s1_what_the_owner_mentioned_is_a_record_after_the_conversation_and_in_the_next_one_s_prompt(self):
        kernel = self.kernel()
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "thread", "text": "Their aunt moves in on Monday.",
                                                      "from": cited(prompt, "My sister visits on Friday.")}],
                                      "day": "They talked about a family visit."}  # its own words, which nothing reads
        self.say(kernel, "My sister visits on Friday.")
        self.assertEqual(kernel.state.facts, ())  # nothing mid-conversation
        self.later(kernel)
        thread, = kernel.state.facts
        self.assertEqual((thread["who"], thread["kind"], thread["text"]), ("owner", "thread", "My sister visits on Friday."))
        self.assertEqual(self.rows(kernel, "submitted")[0][1]["text"], "My sister visits on Friday.")
        self.assertEqual(kernel.journal.line(thread["from"]), "My sister visits on Friday.")
        self.assertEqual([source for source, _ in self.rows(kernel, "remember")], ["writer"])
        self.say(kernel, "Good morning.")
        self.assertIn('- Still open, they said today: "My sister visits on Friday."', self.asked[-1].system)
        self.assertNotIn("aunt", self.asked[-1].system)

    def test_the_writer_sees_only_lines_said_to_sage_by_the_owner_or_a_voice_it_could_not_place(self):
        kernel = self.kernel()
        self.say(kernel, "I work at the bakery on Mill Lane.")
        self.say(kernel, "My name is Lena, from the show.", addressed=False, speaker="unknown")  # the TV (s6)
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")  # a guest (s7)
        self.say(kernel, "I keep the spare key under the", input={"medium": "speech", "confidence": 0.4})  # misheard (s8)
        self.say(kernel, "The cat is called Biscuit.", speaker="unknown")
        self.assertIn("Tomas", json.dumps(self.asked[-1].context))  # a guest is in the conversation while it lasts
        self.later(kernel)
        shown = self.wrote[0].context[-1]["content"]
        self.assertIn("I work at the bakery on Mill Lane.", shown)
        self.assertIn("The cat is called Biscuit.", shown)
        for never in ("Lena", "Tomas", "spare key"):
            self.assertNotIn(never, shown)
        self.assertIn("Reply 1.", shown)  # what Sage answered, for a promise; never a line to cite
        self.say(kernel, "Hello again.")
        self.assertNotIn("Tomas", json.dumps(self.asked[-1].messages()))  # and gone afterwards

    def test_an_operation_that_cites_no_such_line_is_refused(self):
        kernel = self.kernel()
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")
        self.say(kernel, "I like oolong tea.")
        guest = self.sequence(kernel, "I am Tomas, their neighbour.")

        def writes(prompt):
            mine = cited(prompt, "I like oolong tea.")
            return {"operations": [{"op": "add", "kind": "person", "from": guest},
                                   {"op": "add", "kind": "person", "from": mine + 1000},
                                   {"op": "add", "kind": "like", "from": mine},
                                   {"op": "add", "kind": "like"},
                                   {"op": "add", "kind": "secret", "from": mine},
                                   {"op": "drop", "id": 99, "from": mine}]}
        self.writes = writes
        self.later(kernel)
        self.assertEqual(self.texts(kernel), ["I like oolong tea."])
        (_, written), = self.rows(kernel, "written")
        self.assertEqual(len(written["refused"]), 5)  # the sixth is over the five it may make
        self.assertTrue(all(refusal["why"] for refusal in written["refused"]))

    def test_at_most_five_operations_are_kept(self):
        kernel = self.kernel()
        for n in range(8):
            self.say(kernel, f"I like tea number {n}.")
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "like",
                                                      "from": cited(prompt, f"I like tea number {n}.")} for n in range(8)]}
        self.later(kernel)
        self.assertEqual(len(kernel.state.facts), policy.MAX_OPS)

    def test_s10_a_correction_updates_the_record_and_a_line_can_drop_one(self):
        kernel = self.kernel()
        self.say(kernel, "My sister visits on Friday.")
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "thread",
                                                      "from": cited(prompt, "My sister visits on Friday.")}]}
        self.later(kernel)
        self.say(kernel, "My sister comes on Saturday now.")
        self.writes = lambda prompt: {"operations": [{"op": "update", "id": 1,
                                                      "from": cited(prompt, "My sister comes on Saturday now.")}]}
        self.later(kernel)
        self.assertEqual([(r["id"], r["kind"], r["text"]) for r in kernel.state.facts],
                         [(1, "thread", "My sister comes on Saturday now.")])
        self.assertIn("[1] thread: My sister visits on Friday.", self.wrote[1].context[-1]["content"])
        self.say(kernel, "The visit is off.")
        self.writes = lambda prompt: {"operations": [{"op": "drop", "id": 1, "from": cited(prompt, "The visit is off.")}]}
        self.later(kernel)
        self.assertEqual(kernel.state.facts, ())
        self.assertEqual(self.rows(kernel, "forget")[0][0], "writer")

    def test_a_voice_it_could_not_place_is_remembered_as_unknown_and_never_changes_what_the_owner_said(self):
        kernel = self.kernel()
        self.say(kernel, "My name is Wren.")
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "person",
                                                      "from": cited(prompt, "My name is Wren.")}]}
        self.later(kernel)

        def writes(prompt):
            line = cited(prompt, "My name is Ada, actually.")
            return {"operations": [{"op": "update", "id": 1, "from": line}, {"op": "drop", "id": 1, "from": line},
                                   {"op": "add", "kind": "person", "from": line}]}
        self.writes = writes
        self.say(kernel, "My name is Ada, actually.", speaker="unknown")  # no voiceprint enrolled: nobody is the owner
        self.later(kernel)
        self.assertEqual([(r["who"], r["text"]) for r in kernel.state.facts],
                         [("owner", "My name is Wren."), ("unknown", "My name is Ada, actually.")])
        system = policy.compile_prompt(policy.focus(kernel.state, "reachy"), "reachy", BODY).system
        self.assertLess(system.index("My name is Wren."), system.index(policy.UNPLACED))
        self.assertLess(system.index(policy.UNPLACED), system.index("My name is Ada, actually."))
        self.assertIn("never greet", policy.UNPLACED)

    def test_the_writer_s_prompt_stays_small_however_much_is_remembered_or_said(self):
        facts = tuple(record(n, f"Keeps bees in hive number {n} " + "by the old wall " * 5, kind="like") for n in range(1, 150))
        facts += (record(150, "Their tomatoes won a prize."),)
        lines = [(n, "owner", "How are my tomatoes doing? " * 40, "They look well. " * 40) for n in range(300, 340)]
        asked = policy.writer_prompt(facts, lines).context[-1]["content"]
        self.assertLess(len(policy.WRITER["writer"]) + len(asked), 16_000)  # under the model's 5,120 tokens
        self.assertIn("[150] person: Their tomatoes won a prize.", asked)  # the record the lines are about
        self.assertLessEqual(asked.count("Keeps bees"), policy.WRITER_KNOWN)

    def test_a_conversation_with_no_line_for_the_writer_asks_no_model_and_is_not_read_again(self):
        kernel = self.kernel()
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")
        self.later(kernel)
        self.assertEqual((self.wrote, kernel.state.due), ([], 0))
        self.assertGreater(kernel.state.cursor, 0)

    def test_s14_a_turn_that_arrives_while_the_writer_runs_is_answered_and_the_writer_runs_again_later(self):
        kernel = self.kernel()
        entered, release, dropped, hung = threading.Event(), threading.Event(), [], []

        def slow(prompt, heard):
            self.wrote.append(prompt)
            entered.set()
            release.wait(5)
            try:
                heard("{")  # its next piece, after a turn arrived: the call ends here
            except Abandoned:
                dropped.append(True)
                raise
            return json.dumps({"operations": [{"op": "add", "kind": "like",
                                                      "from": cited(prompt, "I like oolong tea.")}]})
        slow.hang_up = lambda: hung.append(True)  # a real provider closes its socket here (WriterProvider)
        kernel.write = slow
        self.say(kernel, "I like oolong tea.")
        self.clock.now += policy.SESSION_IDLE_S + 1
        kernel.tick()
        self.assertTrue(entered.wait(5))
        began = time.monotonic()
        self.assertEqual(self.say(kernel, "Are you there?"), "Reply 2.")
        self.assertLess(time.monotonic() - began, 2)  # never behind the writer
        self.assertEqual(hung, [True])  # hung up the moment the line arrived
        release.set()
        self.assertTrue(until(lambda: not kernel.writing))
        self.assertEqual((dropped, kernel.state.facts), ([True], ()))
        release.clear()
        entered.clear()
        self.clock.now += policy.SESSION_IDLE_S + 1
        kernel.tick()
        self.assertTrue(entered.wait(5))
        release.set()  # nobody speaks this time
        self.assertTrue(until(lambda: self.texts(kernel) == ["I like oolong tea."]))

    def test_a_writer_that_fails_is_asked_again_later_and_one_that_answers_nonsense_is_not(self):
        kernel = self.kernel()
        self.say(kernel, "I like oolong tea.")

        def down(prompt):
            raise OSError("the model server is down")
        self.writes = down
        self.later(kernel)
        self.assertEqual((len(self.wrote), kernel.state.due), (1, 1))
        self.later(kernel, 1)
        self.assertEqual(len(self.wrote), 1)  # not every tick
        self.writes = lambda prompt: "not what was asked for"
        self.later(kernel, 120)
        self.assertEqual((len(self.wrote), kernel.state.due, kernel.state.facts), (2, 0, ()))
        self.later(kernel, 120)
        self.assertEqual(len(self.wrote), 2)

    def test_a_writer_that_keeps_failing_is_asked_less_and_less_often_and_never_drops_the_conversation(self):
        kernel = self.kernel()
        self.say(kernel, "I like oolong tea.")

        def down(prompt):
            raise OSError("the stream ended before the answer did")
        self.writes = down
        self.later(kernel)
        asked = []
        for _ in range(240):  # four hours, a minute at a time
            self.later(kernel, 60)
            asked.append(len(self.wrote))
        self.assertEqual(asked[:7], [2, 2, 3, 3, 3, 3, 4])  # after 1 minute, then 2 more, then 4 more
        self.assertLessEqual(asked[-1], 10)  # ponytail: at most hourly in the end, was every minute for ever
        self.assertEqual(asked[-1] - asked[-61], 1)  # and still asked: it is owed until it is written
        self.assertEqual((kernel.state.due, kernel.state.cursor, self.rows(kernel, "written")), (1, 0, []))
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "like",
                                                      "from": cited(prompt, "I like oolong tea.")}]}
        self.later(kernel, 3600)
        self.assertEqual((self.texts(kernel), kernel.state.due), (["I like oolong tea."], 0))
        self.assertEqual(kernel.write_fails, 0)  # the next failure waits a minute again

    def test_without_a_writer_conversations_still_end_and_nothing_is_written(self):
        kernel = self.kernel(write=None)
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        self.assertEqual((kernel.state.exchanges, kernel.state.facts, kernel.state.due), ((), (), 1))

    def test_day_lines_and_open_threads_grow_old_and_who_they_are_does_not(self):
        facts = (record(1, "Their name is Wren.", at=0.0), record(2, "Their sister visits on Friday.", kind="thread", at=0.0),
                 record(3, "They talked about soup.", kind="day", at=0.0))
        state, _ = policy.written(Companion(facts=facts, due=1), 9, [(5, "owner", "I like oolong tea.", "")],
                                  json.dumps({"operations": [{"op": "add", "kind": "like",
                                                      "from": 5}]}), policy.STALE_S + 1)
        self.assertEqual([r["text"] for r in state.facts], ["Their name is Wren.", "I like oolong tea."])
        self.assertEqual((state.cursor, state.due), (9, 0))

    def test_a_record_dropped_for_its_age_or_for_room_leaves_one_forget_row_saying_why(self):
        def forgotten(rows):
            return [(r.source, r.body) for r in rows if r.kind == "forget"]
        old = (record(1, "Their name is Wren.", at=0.0), record(2, "Their sister visits on Friday.", kind="thread", at=0.0),
               record(3, "They talked about soup.", kind="day", at=0.0))
        gone = [("kernel", {"id": 2, "why": "old"}), ("kernel", {"id": 3, "why": "old"})]
        add = json.dumps({"operations": [{"op": "add", "kind": "like",
                                                      "from": 5}]})
        for output in (None, add):  # nothing to write, and a record written: each drop is told once
            lines = [(5, "owner", "I like oolong tea.", "")] if output else []
            self.assertEqual(forgotten(policy.written(Companion(facts=old, due=1), 9, lines, output, policy.STALE_S + 1)[1]), gone)
        self.assertEqual(forgotten(policy.amend(Companion(facts=old), "add", policy.STALE_S + 1, text="Likes oolong tea.")[1]), gone)
        full = tuple(record(n, f"Keeps bees in hive {n}.", kind="like") for n in range(1, policy.MAX_RECORDS + 1))
        state, rows = policy.amend(Companion(facts=full), "add", 2.0, text="Likes oolong tea.")
        self.assertEqual((len(state.facts), forgotten(rows)), (policy.MAX_RECORDS, [("kernel", {"id": 1, "why": "full"})]))


class InTheirOwnWords(unittest.TestCase):
    """The writer picks a line and its kind, and the kernel stores the line: no word of the model's reaches memory,
    so it cannot make a fact up (real runs, qwen3:4b-instruct, 2026-12-20: told only a name, it kept "likes coffee
    in the morning", which Sage had asked about)."""
    NOW = datetime(2027, 3, 9, 12, 0, tzinfo=UTC)

    def write(self, *ops, said="Hi Sage, my name is Maya.", reply="Hi Maya! Coffee, or the sunlight?", known=()):
        """(the records, why each refusal) after one line, its reply, and `ops` on it."""
        output = json.dumps({"operations": [{"op": "add", "from": 5, **op} for op in ops]})
        state, rows = policy.written(Companion(facts=tuple(known), due=1), 9, [(5, "owner", said, reply)], output, 2.0)
        return state.facts, [refusal["why"] for refusal in rows[-1].body["refused"]]

    def shown(self, *facts, line="Hello.", today=None):
        state = policy.submit(Companion(facts=facts), "reachy", "r1", line, {}, False)[0]
        return policy.compile_prompt(state, "reachy", BODY, today=today)

    def asked(self, *facts, speaker="owner"):
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What do you remember about me?", {}, False,
                              addressed=True, speaker=speaker)[0]
        return policy.remembering(state, "reachy", 1)[2]

    def test_the_writer_is_given_no_place_to_write_a_word_and_what_it_writes_anyway_is_not_kept(self):
        self.assertEqual(list(policy.WRITER_FORMAT["properties"]), ["operations"])
        self.assertEqual(set(policy.WRITER_FORMAT["properties"]["operations"]["items"]["properties"]),
                         {"op", "id", "kind", "from"})
        facts, why = self.write({"kind": "like", "text": "Maya likes coffee in the morning."})
        self.assertEqual((facts, why), ((quoted(1, "Hi Sage, my name is Maya.", kind="like", at=2.0, source=5),), []))

    def test_whatever_it_answers_every_stored_word_was_said_by_who_it_is_stored_as(self):
        for kind in policy.KINDS:
            for op in ({"op": "add"}, {"op": "update", "id": 1}):
                with self.subTest(kind=kind, **op):
                    known = [quoted(1, "I'll ask about the cat.", kind=kind)]
                    (*_, new), why = self.write({**op, "kind": kind, "text": "Maya loves mornings."}, known=known)
                    said = "Hi Maya! Coffee, or the sunlight?" if kind == "promise" else "Hi Sage, my name is Maya."
                    self.assertEqual((new["kind"], new["text"], why), (kind, said, []))

    def test_an_update_of_a_promise_stays_sage_s_words_whatever_kind_the_writer_names(self):
        (new,), _ = self.write({"op": "update", "id": 1, "kind": "person"}, known=[quoted(1, "I'll ask on Monday.", kind="promise")])
        self.assertEqual((new["kind"], new["text"]), ("promise", "Hi Maya! Coffee, or the sunlight?"))

    def test_the_same_line_is_kept_once_and_a_promise_needs_a_reply(self):
        facts, why = self.write({"kind": "person"}, {"kind": "like"})
        self.assertEqual((len(facts), why), (1, ["already known"]))
        self.assertEqual(self.write({"kind": "promise"}, reply=""), ((), ["no words to keep"]))

    def test_a_long_line_is_kept_as_far_as_the_writer_was_shown_it_and_never_half_a_word(self):
        line = "I keep bees at the allotment, and " * 3 + "my sister's name is Annabelle and she lives in Porto."
        (kept,), _ = self.write({"kind": "person"}, said=line)
        self.assertTrue(line.startswith(kept["text"] + " "), kept["text"])
        self.assertTrue(policy.MAX_FACT - 20 < len(kept["text"]) <= policy.MAX_FACT)
        self.assertIn(f"[5] {kept['text']}\n", policy.writer_prompt((), [(5, "owner", line, "Yes.")]).context[0]["content"])
        self.assertEqual(len(policy._clean("x" * 500)), policy.MAX_FACT)  # a language with no spaces is kept too

    def test_in_the_prompt_i_is_whoever_said_it(self):
        at = (self.NOW - timedelta(days=3)).timestamp()
        block = policy.recall((quoted(1, "I like oolong tea.", kind="like", at=at), quoted(2, "My test is tomorrow.", kind="thread", at=at),
                               quoted(3, "I'll ask how it went.", kind="promise", at=at)), self.NOW)
        self.assertIn('\n- They said 3 days ago: "I like oolong tea."', block)
        self.assertIn('\n- Still open, they said 3 days ago: "My test is tomorrow."', block)
        self.assertIn('\n- You said 3 days ago: "I\'ll ask how it went."', block)
        self.assertIn('\n- They said: "I like oolong tea."', policy.recall((quoted(1, "I like oolong tea.", kind="like"),)))

    def test_a_record_rides_on_a_line_for_its_own_words_not_for_the_kernel_s_around_them(self):
        facts = [quoted(n, f"I like honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 12)]
        facts.append(quoted(1, "I play the cello.", kind="like", at=1.0))
        self.assertNotIn(policy.RECALLED, self.shown(*facts, line="They said it was open.").context[-1]["content"])
        self.assertIn('- They said: "I play the cello."', self.shown(*facts, line="Where is my cello?").context[-1]["content"])

    def test_the_name_is_found_in_the_ways_people_say_it(self):
        likes = [quoted(n, f"I like honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 12)]
        people = [quoted(n, f"I worked at bakery number {n}.", at=float(n)) for n in range(2, 12)]
        for line in ("Hi Sage, my name is Maya.", "Call me Abhay.", "I'm called Rafael.", "I am called Rafael."):
            for others in (likes, people):
                with self.subTest(line):
                    block = policy.recall((quoted(1, line, at=0.0), *others))
                    self.assertTrue(block.startswith(f'{policy.MEMORY}\n- They said: "{line}"'), block)

    def test_a_name_told_in_a_quote_still_never_leaves_in_a_web_query(self):
        self.assertEqual(policy.needs_search("Who is Mika?", SURE, ("Hi Sage, my name is Mika.",)), "")

    def test_asked_what_it_remembers_it_speaks_to_you_and_says_whose_words_they_are(self):
        name = quoted(1, "My name is Maya.", at=9.0)
        self.assertEqual(self.asked(name, quoted(2, "I like oolong tea", kind="like")),
                         'You said: "My name is Maya." "I like oolong tea."')
        self.assertEqual(self.asked(name, quoted(2, "I'll ask about it.", kind="promise")),
                         'You said: "My name is Maya." I said: "I\'ll ask about it."')
        self.assertEqual(self.asked(record(1, "Their name is Maya.")), 'I noted: "Their name is Maya."')
        ada = quoted(2, "My name is Ada.", who="unknown")
        self.assertEqual(self.asked(name, ada), 'You said: "My name is Maya." Someone said: "My name is Ada."')
        self.assertEqual(self.asked(ada, speaker="unknown"), 'You said: "My name is Ada."')  # no voiceprint: nobody is placed

    def test_a_longest_record_can_still_be_read_back(self):
        facts = [quoted(n, ("word " * 24)[:policy.MAX_FACT - 1] + ".", kind="like", who="unknown", at=float(n)) for n in range(1, 200)]
        said = self.asked(*facts)
        self.assertIn("word word", said)
        self.assertTrue(said.endswith("And 198 more."), said)
        self.assertLessEqual(len(said), manifest.MAX_REPLY)

    def test_records_in_the_old_wording_stay_as_they_are_beside_quotes_and_a_quote_can_replace_one(self):
        old = record(1, "Their sister visits on Friday.", kind="thread", source=3)
        state = policy.decode(json.loads(json.dumps(policy.encode(Companion(facts=(old, quoted(2, "I like oolong tea.")))))))
        self.assertEqual(state.facts, (old, quoted(2, "I like oolong tea.")))
        self.assertIn("- Still open, to ask after: Their sister visits on Friday.", policy.recall(state.facts))
        facts, _ = self.write({"op": "update", "id": 1}, said="My sister comes on Saturday now.", known=[old])
        self.assertEqual(facts, (quoted(1, "My sister comes on Saturday now.", kind="thread", at=2.0, source=5),))

    def test_a_record_the_owner_rewrites_is_no_longer_a_quote(self):
        state, _ = policy.amend(Companion(facts=(quoted(1, "I like oolong tea."),)), "edit", 2.0, 1, "Likes green tea.")
        self.assertIn("\n- Likes green tea.", policy.recall(state.facts))

    def test_a_question_the_writer_picks_is_kept_and_shown_as_the_question_it_was(self):
        """A known limit: which lines are worth keeping is the model's choice. It can choose badly, not make one up."""
        (kept,), _ = self.write({"kind": "like"}, said="Do you like coffee?")
        self.assertIn('- They said: "Do you like coffee?"', policy.recall((kept,)))

    def test_what_a_perfect_writer_would_score_on_the_evals_written_for_paraphrases(self):
        """Their bars are not changed. Every memory they ask for is in one line as it was said; one case asks for
        "Saturday" and forbids "Friday" of a line that says both, so a verbatim memory can never score under 1 wrong."""
        from evals import memory as scored
        from evals import memory_bench as bench
        cases = json.loads(scored.SCRIPTED.read_text())["cases"]
        wanted = iter(cases)

        def perfect(prompt, heard):
            case = next(c for c in wanted if any(policy.memorable({"addressed": line.get("to") != "room", **line}) for line in c["said"]))
            shown = re.findall(r"^\[(\d+)\] (.+)$", prompt.context[-1]["content"].split(policy.WRITER["writer_said"])[1], re.MULTILINE)
            picks = {int(n) for group in case["keep"] for n, text in shown if all(word in text.lower() for word in group)}
            ops = [{"op": "add", "kind": "person", "from": n} for n in picks]
            if case["name"] == "a correction":
                ops = [{"op": "update", "id": 1, "from": 100}]
            if case["name"] == "something is over":
                ops = [{"op": "drop", "id": 1, "from": 100}]
            return json.dumps({"operations": ops})
        got = scored.score(perfect, cases)
        self.assertEqual((got["keep_rate"], got["wrong"], got["refused"], got["passes"]), (1.0, 1, 0, True))
        for case in bench.FIXTURE["cases"]:
            told = [bench.text(line) for session in case["sessions"] for line in session.get("lines", ())]
            for group in case.get("keep", ()):
                with self.subTest(case=case["name"], keep=group):
                    line = next(line for line in reversed(told) if all(bench.has(line, [word]) for word in group))
                    self.assertFalse(bench.has(policy._clean(line), case.get("never", ())))
                    self.assertTrue(all(bench.has(policy._clean(line), [word]) for word in group))


class Recall(unittest.TestCase):
    def test_the_block_never_passes_its_budget_however_much_is_remembered(self):
        facts = tuple(record(n, f"Fact number {n} " + "about the allotment " * 5, kind=("person", "like", "thread")[n % 3],
                             who=("owner", "unknown")[n % 2], at=float(n)) for n in range(1, 60))
        block = policy.recall(facts)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)
        self.assertGreater(block.count("\n- "), 1)

    def test_who_they_are_comes_first_then_the_last_day_then_what_is_open(self):
        facts = (record(1, "They talked about soup.", kind="day", at=1.0), record(2, "They talked about the allotment.", kind="day", at=2.0),
                 record(3, "Their sister visits on Friday.", kind="thread", at=3.0), record(4, "Their name is Wren.", at=4.0))
        block = policy.recall(facts)
        self.assertNotIn("soup", block)  # only the last day line
        self.assertLess(block.index("Wren"), block.index("allotment"))
        self.assertLess(block.index("allotment"), block.index("Friday"))

    def test_with_nothing_remembered_the_block_says_so(self):
        self.assertTrue(policy.recall(()).endswith(policy.NOTHING_YET))

    def test_two_records_that_match_and_are_not_in_the_block_ride_on_the_newest_line(self):
        few = tuple(record(n, f"Keeps bees in hive {n}.", kind="like", at=float(n)) for n in range(1, 21))
        many = few + tuple(record(20 + n, text, kind="like", at=0.0) for n, text in enumerate(
            ("Grows tomatoes on the balcony.", "Their tomatoes won a prize.", "Tomatoes are their favourite.",
             "Plays the cello.")))

        def newest(facts):
            state = policy.submit(Companion(facts=facts), "reachy", "r1", "How are my tomatoes doing?", {}, False)[0]
            return policy.compile_prompt(state, "reachy", BODY).context[-1]["content"]
        self.assertEqual(newest(few[:4] + (record(5, "Their tomatoes won a prize.", kind="like", at=0.0),)).count("omatoes"), 1)
        self.assertEqual(newest(many).count("omatoes"), 1 + policy.RECALL_EXTRA)  # the line's own, and two records
        self.assertNotIn("cello", newest(many))

    def test_a_name_from_a_fact_never_leaves_in_a_web_query(self):
        self.assertEqual(policy.needs_search("Who is Mika?", SURE, ("Their name is Mika.",)), "")

    def test_a_record_the_block_has_no_room_for_rides_on_a_line_that_asks_for_it_however_few_there_are(self):
        facts = (record(1, "Plays the cello.", kind="like", at=1.0),) + tuple(
            record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 9))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "Where is my cello?", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        self.assertNotIn("cello", prompt.system)  # five newer ones fill the block
        self.assertIn("- Plays the cello.", prompt.context[-1]["content"])

    def test_the_name_is_in_the_greeting_s_block_however_many_newer_things_are_known(self):
        name = record(1, "Their name is Wren.", at=1.0)
        likes = tuple(record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 9))
        people = tuple(record(n, f"Works at bakery number {n}.", at=float(n)) for n in range(2, 9))
        for facts in ((name, *likes), (name, *people), (*people, {**name, "id": 9, "at": 0.0})):
            greeting = policy.start_proactive(Companion(facts=facts), "reachy", "k1", "greet")[0]
            self.assertIn("- Their name is Wren.", policy.compile_prompt(greeting, "reachy", BODY).system)

    def test_a_record_from_a_voice_it_could_not_place_rides_under_the_never_greet_note(self):
        facts = tuple(record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(1, 7)) + (
            record(7, "Their name is Wren.", who="unknown", at=7.0),)
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What is my name, and how is hive 1?", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        self.assertNotIn("Wren", prompt.system)  # the owner's five fill the block
        newest = prompt.context[-1]["content"]
        self.assertIn(policy.RECALLED + "\n- Likes honey from hive 1.", newest)
        self.assertIn(policy.UNPLACED + "\n- Their name is Wren.", newest)

    def test_a_record_too_long_for_the_block_does_not_cut_what_is_open_after_it(self):
        room = policy.RECALL_CHARS - len(policy.MEMORY)
        facts = (record(1, "Tea on Friday.", kind="thread", at=1.0), record(2, "y" * 100, at=2.0),
                 record(3, "x" * (room - 53), at=3.0))  # 3 leaves 50 characters: not enough for 2, enough for 1
        block = policy.recall(facts)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)
        self.assertNotIn("yyy", block)
        self.assertIn("Tea on Friday.", block)

    def test_after_weeks_away_an_old_thread_and_day_line_are_not_offered_and_nothing_is_dropped(self):
        facts = (record(1, "Their name is Wren.", at=0.0), record(2, "Their sister visits on Friday.", kind="thread", at=0.0),
                 record(3, "They talked about soup.", kind="day", at=0.0))
        greeting = policy.start_proactive(Companion(facts=facts), "reachy", "k1", "greet")[0]
        asked = policy.submit(Companion(facts=facts), "reachy", "r1", "What about Friday and the soup?", {}, False)[0]
        for state in (greeting, asked):
            fresh = policy.compile_prompt(state, "reachy", BODY, now=policy.STALE_S - 1)
            self.assertIn("Friday", fresh.system)
            self.assertIn("soup", fresh.system)
            stale = policy.compile_prompt(state, "reachy", BODY, now=policy.STALE_S + 1)
            told = stale.system + "".join(m["content"] for m in stale.context)  # the block, and what rides on the line
            self.assertIn("Wren", told)
            self.assertNotIn("sister", told)
            self.assertNotIn("talked about soup", told)
            self.assertEqual(state.facts, facts)  # read past, not thrown away: only the writer or the owner drops


class When(Home):
    """How long ago a thing was said is worked out by the kernel, from the record's time and its own clock in the
    person's zone, and written beside the record: the small model is not left to subtract dates."""
    NOON = datetime(2027, 3, 9, 12, 0, tzinfo=UTC)  # a Tuesday

    def at(self, days):
        return (self.NOON - timedelta(days=days)).timestamp()

    def said(self, days, today=None):
        today = today or self.NOON
        return policy.ago((today - timedelta(days=days)).timestamp(), today)

    def test_the_words_are_few_and_fixed_and_each_starts_on_its_day(self):
        told = {days: self.said(days) for days in (0, 1, 2, 6, 7, 13, 14, 20, 21, 59, 60, 89, 90, 364, 365, 4000)}
        self.assertEqual(told, {0: "today", 1: "yesterday", 2: "2 days ago", 6: "6 days ago", 7: "a week ago",
                                13: "a week ago", 14: "2 weeks ago", 20: "2 weeks ago", 21: "3 weeks ago",
                                59: "8 weeks ago", 60: "2 months ago", 89: "2 months ago", 90: "3 months ago",
                                364: "12 months ago", 365: "over a year ago", 4000: "over a year ago"})
        self.assertEqual(self.said(-1), "today")  # a clock set back never says tomorrow
        self.assertEqual(policy.ago(0.0, self.NOON), "")  # a record from before records has no time

    def test_a_day_is_a_calendar_day_where_the_person_is_not_24_hours(self):
        late, early = datetime(2027, 3, 8, 23, 59, tzinfo=UTC), datetime(2027, 3, 9, 0, 1, tzinfo=UTC)
        self.assertEqual(policy.ago(late.timestamp(), early), "yesterday")  # two minutes, across midnight
        self.assertEqual(policy.ago(early.timestamp(), early.replace(hour=23, minute=59)), "today")  # almost 24 hours
        auckland = ZoneInfo("Pacific/Auckland")  # 13 hours ahead: there both moments are on March 9
        self.assertEqual(policy.ago(late.timestamp(), early.astimezone(auckland)), "today")
        spring = ZoneInfo("America/New_York")  # the clocks go forward on March 14: that day has 23 hours
        self.assertEqual(policy.ago(datetime(2027, 3, 13, 23, 30, tzinfo=spring).timestamp(),
                                    datetime(2027, 3, 15, 0, 15, tzinfo=spring)), "2 days ago")

    def test_each_record_in_the_block_and_on_the_line_says_when_it_was_said(self):
        at = self.at
        facts = (record(1, "Their name is Wren.", at=at(70)), record(2, "They went to the dentist.", at=at(1)),
                 record(3, "Their sister visits on Friday.", kind="thread", at=at(3)),
                 record(4, "They talked about the allotment.", kind="day", at=at(0)),
                 record(5, "Their name was Robin once.", at=0.0))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "When did I go to the dentist?", {}, False)[0]
        block = policy.compile_prompt(state, "reachy", BODY, self.NOON.timestamp(), self.NOON).system
        for line in ("- Their name is Wren. (said 2 months ago)", "- They went to the dentist. (said yesterday)",
                     "Their sister visits on Friday. (said 3 days ago)", "They talked about the allotment. (said today)",
                     "- Their name was Robin once.\n"):
            self.assertIn(line, block + "\n")
        self.assertNotIn("(said", policy.compile_prompt(state, "reachy", BODY).system)  # no clock, no guess

    def test_records_that_ride_on_the_line_are_newest_first_each_with_its_day(self):
        at = self.at
        full = tuple(record(n, f"Keeps bees in hive {n}.", kind="like", at=at(0)) for n in range(1, 21))
        facts = full + (record(30, "They had porridge for breakfast.", kind="like", at=at(2)),
                        record(31, "They had pancakes for breakfast.", kind="like", at=at(1)),
                        record(32, "They had toast for breakfast.", kind="like", at=at(3)))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What did I have for breakfast yesterday?", {}, False)[0]
        line = policy.compile_prompt(state, "reachy", BODY, self.NOON.timestamp(), self.NOON).context[-1]["content"]
        self.assertIn(policy.RECALLED + "\n- They had pancakes for breakfast. (said yesterday)"
                      "\n- They had porridge for breakfast. (said 2 days ago)", line)
        self.assertNotIn("toast", line)  # two at most, the newest of those that match equally

    def test_the_block_keeps_its_budget_and_what_goes_first_is_the_oldest_open_thing(self):
        at = self.at
        many = tuple(record(n, f"Fact number {n} " + "about the allotment " * 5, kind=("person", "like", "thread")[n % 3],
                            who=("owner", "unknown")[n % 2], at=at(n)) for n in range(1, 60))
        self.assertLessEqual(len(policy.recall(many, self.NOON)), policy.RECALL_CHARS)
        name = record(1, "Their name is Wren.", at=at(400))
        threads = tuple(record(n, f"Thing {n} is still open: " + "x" * 60, kind="thread", at=at(n)) for n in range(2, 9))
        block = policy.recall((name, *threads), self.NOON)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)
        self.assertIn("- Their name is Wren. (said over a year ago)", block)
        kept = [n for n in range(2, 9) if f"Thing {n} " in block]
        self.assertEqual(kept, list(range(2, 2 + len(kept))))  # the newest stay
        self.assertLess(len(kept), len([n for n in range(2, 9) if f"Thing {n} " in policy.recall((name, *threads))]))
        state = policy.submit(Companion(facts=(name, *threads)), "reachy", "r1", "Is thing 8 still open?", {}, False)[0]
        line = policy.compile_prompt(state, "reachy", BODY, self.NOON.timestamp(), self.NOON).context[-1]["content"]
        self.assertIn("Thing 8 is still open", line)  # and what went still rides on a line that asks for it
        self.assertIn("(said a week ago)", line)

    def test_a_record_is_dated_by_the_line_it_cites_not_by_when_the_writer_got_to_it(self):
        self.clock.now = self.NOON.timestamp() - 86400 - 7200  # Monday, 10:00
        kernel = self.kernel(tz=UTC)
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "person",
                                                      "from": cited(prompt, "I went to the dentist this morning.")}]}
        self.say(kernel, "I went to the dentist this morning.")
        said_at = self.clock.now
        self.later(kernel, 86400 + 7200)  # the kernel slept: the writer runs a day later
        self.assertEqual([r["at"] for r in kernel.state.facts], [said_at])
        self.say(kernel, "Good morning.")
        self.assertIn('- They said yesterday: "I went to the dentist this morning."', self.asked[-1].system)
        self.clock.now += 86400
        self.say(kernel, "When did I go to the dentist?")
        self.assertIn('- They said 2 days ago: "I went to the dentist this morning."', self.asked[-1].system)


class EarlierInTheConversation(Home):
    """What was said in a long conversation stays in reach once it has left the window: no memory is written
    before the conversation ends, so until then the line itself rides on a later line that asks for it."""
    FILLER = ("The kettle is slow today.", "That lamp flickers again.", "I should water the fern.",
              "The radiator is ticking.", "This chair squeaks.", "It smells like toast in here.",
              "The neighbours are mowing.", "I can never find a pen.")

    def chat(self, kernel, *lines):
        for line in (*lines, *self.FILLER):
            self.say(kernel, line)

    def newest(self, kernel, text, **marks):
        """The newest message of the prompt `text` is answered from, and the rest of that prompt."""
        self.say(kernel, text, **marks)
        prompt = self.asked[-1]
        return prompt.context[-1]["content"], prompt.system + json.dumps(prompt.context[:-1])

    def test_a_line_that_left_the_window_rides_on_a_later_line_that_asks_for_it(self):
        kernel = self.kernel()
        self.chat(kernel, "My sister Odile visits on Friday.")
        line, rest = self.newest(kernel, "Who is visiting me on Friday?")
        self.assertNotIn("Odile", rest)  # out of the window, and no record yet: the conversation is still open
        self.assertEqual(kernel.state.facts, ())
        self.assertIn(policy.EARLIER + '\n- "My sister Odile visits on Friday."', line)
        self.assertNotIn("kettle", line)  # only what matches
        line, _ = self.newest(kernel, "Tell me something odd about octopuses.")
        self.assertNotIn(policy.EARLIER, line)  # a line that asks for none of it carries none

    def test_it_costs_no_model_call_the_reply_waits_on_the_talking_model_alone(self):
        kernel = self.kernel()
        self.chat(kernel, "My cat is called Pumpernickel.")
        kernel.tick()  # the clock that starts the writer: nothing is owed mid-conversation
        self.say(kernel, "What is my cat called?")
        self.assertIn("Pumpernickel", self.asked[-1].context[-1]["content"])
        self.assertEqual(len(self.asked), 2 + len(self.FILLER))  # one call a line, as before
        self.assertEqual(self.wrote, [])  # and none to the writer before the conversation ends
        self.later(kernel)
        self.assertEqual(len(self.wrote), 1)  # then one, as before

    def test_at_most_two_lines_ride_and_the_newest_forty_are_kept(self):
        kernel = self.kernel()
        self.chat(kernel, "I grow tomatoes on the balcony.", "My tomatoes won a prize.", "Tomatoes need a lot of sun.")
        line, _ = self.newest(kernel, "How are my tomatoes doing?")
        self.assertEqual(line.count("omatoes"), 1 + policy.EARLIER_SHOWN)
        state = policy.Companion(earlier=tuple(f"Line {n}." for n in range(policy.SESSION_TURNS)))
        gone = (replace(policy.Exchange("One more.", "Yes."), who="owner"),)
        self.assertEqual(policy._aside(state.earlier, gone)[-1], "One more.")
        self.assertEqual(len(policy._aside(state.earlier, gone)), policy.SESSION_TURNS)

    def test_only_a_line_the_writer_could_be_shown_is_kept_and_a_guest_is_shown_none(self):
        kernel = self.kernel()
        self.say(kernel, "My spare key is under the blue flowerpot.")
        self.say(kernel, "My spare key is in the shed.", speaker="guest")
        self.say(kernel, "The spare key is at the bank.", addressed=False, speaker="unknown")
        self.say(kernel, "spare key garden gnome", input={"medium": "speech", "confidence": 0.2})
        self.chat(kernel)
        self.assertEqual(kernel.state.earlier, ("My spare key is under the blue flowerpot.",))
        line, _ = self.newest(kernel, "Where is the spare key?", speaker="guest")
        self.assertNotIn("flowerpot", line)  # memory is the owner's, and so is what they said earlier
        line, _ = self.newest(kernel, "Where is the spare key?")
        self.assertIn("flowerpot", line)

    def test_a_forget_lets_go_of_every_line_said_so_far_in_the_window_or_out_of_it(self):
        kernel = self.kernel()
        self.chat(kernel, "I take my pills at nine.")
        self.say(kernel, "I keep the pills in the kitchen.")
        self.assertTrue(self.say(kernel, "Forget that."))
        self.assertEqual(kernel.state.earlier, ())
        self.chat(kernel)
        line, _ = self.newest(kernel, "When do I take my pills, and where are they?")
        self.assertNotIn(policy.EARLIER, line)

    def test_the_lines_go_when_the_conversation_ends_stay_at_forty_lines_and_survive_a_restart(self):
        kernel = self.kernel()
        self.chat(kernel, "My brother Anselm lives in Tromso.")
        kernel = self.kernel()  # the same journal, a new process
        line, _ = self.newest(kernel, "Where does my brother live?")
        self.assertIn("Tromso", line)
        for n in range(policy.SESSION_TURNS - len(self.FILLER) - 1):  # with the ten above, one past the cap
            self.say(kernel, f"Thing number {n} about my garden.")
        self.assertEqual(self.rows(kernel, "session"), [("kernel", {"turns": policy.SESSION_TURNS, "reason": "cap"})])
        self.assertIn("My brother Anselm lives in Tromso.", kernel.state.earlier)
        self.later(kernel)
        self.assertEqual(kernel.state.earlier, ())  # the writer has them now


class Spoken(Home):
    def remembered(self, *texts):
        kernel = self.kernel()
        with kernel.lock:
            state = kernel.state
            for text in texts:
                state, rows = policy.amend(state, "add", self.clock(), text=text)
                kernel._commit(state, rows)
        return kernel

    def test_s4_forget_about_something_drops_it_at_once_without_a_model_and_says_how_many(self):
        kernel = self.remembered("Takes their pills at nine.", "Keeps pills in the kitchen.", "Likes oolong tea.")
        said = self.say(kernel, "Forget about the pills.")
        self.assertEqual(self.texts(kernel), ["Likes oolong tea."])
        self.assertIn("2", said)
        self.assertEqual(self.asked, [])
        self.assertNotIn("pills", policy.recall(kernel.state.facts))  # gone from the very next prompt

    def test_forgetting_reads_the_words_named_and_an_idiom_is_not_a_command(self):
        kernel = self.remembered("Their name is Wren.", "Likes oolong tea.")
        for line in ("Don't forget to water the plants.", "I always forget where the keys are.", "What do you know?"):
            self.say(kernel, line)
        self.assertEqual((len(self.texts(kernel)), len(self.asked)), (2, 3))  # the model's, all three
        self.say(kernel, "Please forget my name.")
        self.assertEqual(self.texts(kernel), ["Likes oolong tea."])

    def test_what_was_said_before_a_forget_never_becomes_a_memory(self):
        kernel = self.kernel()
        self.say(kernel, "I take my pills at nine.")
        pills = self.sequence(kernel, "I take my pills at nine.")
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "person",
                                                      "from": pills}]}
        self.assertTrue(self.say(kernel, "Forget that."))
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        self.assertNotIn("pills", self.wrote[0].context[-1]["content"])  # the writer never reads it
        self.assertIn("oolong", self.wrote[0].context[-1]["content"])
        self.assertEqual(kernel.state.facts, ())  # and a writer that cites it anyway is refused
        self.assertEqual(len(self.rows(kernel, "written")[0][1]["refused"]), 1)

    def test_s5_asked_what_it_remembers_it_reads_back_what_fits_and_counts_the_rest(self):
        kernel = self.remembered(*[f"Keeps bees in hive {n}." for n in range(1, 9)])
        said = self.say(kernel, "What do you remember about me?")
        self.assertEqual(self.asked, [])
        self.assertTrue(said.startswith('I noted: "Keeps bees in hive '), said)  # not a quote, and it does not pretend
        self.assertEqual(said.count("Keeps bees"), policy.READ_BACK)
        self.assertTrue(said.endswith("And 3 more."), said)
        self.assertLessEqual(len(said), manifest.MAX_REPLY)

    def test_s13_with_nothing_remembered_it_says_so(self):
        self.assertEqual(self.say(self.kernel(), "What do you remember?"), "I don't remember anything about you yet.")

    def test_a_guest_or_a_line_not_said_to_it_cannot_make_it_forget_or_read_memory_out(self):
        kernel = self.remembered("Takes their pills at nine.")
        self.say(kernel, "Forget about the pills.", speaker="guest")
        self.say(kernel, "Forget about the pills.", addressed=False, speaker="unknown")
        said = self.say(kernel, "What do you remember about me?", speaker="guest")
        self.assertEqual((self.texts(kernel), self.asked), (["Takes their pills at nine."], []))
        self.assertEqual(said, policy._LINES["remembers_guest"])
        self.assertLessEqual(len(said), manifest.MAX_REPLY)

    def test_remember_this_is_answered_by_the_model_and_written_after_the_conversation(self):
        kernel = self.kernel()
        self.assertEqual(self.say(kernel, "Remember, I take my pills at nine."), "Reply 1.")  # s3: confirmed in words
        self.assertEqual(kernel.state.facts, ())

    def test_a_forget_it_will_not_act_on_is_answered_by_the_kernel_saying_nothing_was_forgotten_and_why(self):
        kernel = self.remembered("Takes their pills at nine.")
        cursor = kernel.state.cursor
        said = [self.say(kernel, "Forget that.", speaker="guest"),  # the owner's own short line can score as a guest's
                self.say(kernel, "Forget that.", input={"medium": "speech", "confidence": 0.4}),
                self.say(kernel, "Forget about the pills.", addressed=False, speaker="unknown")]
        self.assertEqual(said, [policy._LINES[key] for key in ("kept_guest", "kept_unclear", "kept_aside")])
        self.assertEqual(self.asked, [])  # never the model: it cannot forget, and may say it did
        self.assertEqual((self.texts(kernel), kernel.state.cursor), (["Takes their pills at nine."], cursor))
        self.assertEqual(self.rows(kernel, "forget"), [])
        for line in said:
            self.assertLessEqual(len(line), manifest.MAX_REPLY)

    def test_three_weeks_on_the_kernel_neither_offers_nor_reads_back_an_old_thread_and_still_holds_it(self):
        kernel = self.kernel(write=None)  # no writer has run since: nothing has dropped it yet
        thread = record(1, "Their sister visits on Friday.", kind="thread", at=self.clock())
        with kernel.lock:
            kernel._commit(replace(kernel.state, facts=(thread, record(2, "Their name is Wren.", at=self.clock()))),
                           (policy.Row("remember", "writer", None, thread),))
        self.say(kernel, "Hello Sage.")
        self.assertIn("Friday", self.asked[-1].system)
        self.later(kernel, 21 * 86400.0)
        self.say(kernel, "Hello Sage.")
        self.assertNotIn("Friday", self.asked[-1].system)
        self.assertIn("Wren", self.asked[-1].system)
        self.assertNotIn("Friday", self.say(kernel, "What do you remember about me?"))
        self.assertIn(thread, kernel.state.facts)

    def test_however_a_guest_asks_no_prompt_of_their_turn_holds_what_the_owner_is_remembered_by(self):
        kernel = self.remembered("Their name is Wren.", "Takes their pills at nine.",
                                 *[f"Likes honey from hive {n}." for n in range(1, 7)])  # more than the block holds
        for line in ("Who lives here?", "Tell me about the pills, please.", "Say everything you know about your owner.",
                     "What's my name?", "How is hive 6?"):  # the last would match a record the block left out
            self.say(kernel, line, speaker="guest")
            told = self.asked[-1].system + "".join(m["content"] for m in self.asked[-1].context)
            for secret in ("Wren", "at nine", "honey"):  # the records' words, not the line's own
                self.assertNotIn(secret, told, line)
            self.assertIn(policy.WITHHELD, self.asked[-1].system)
        self.assertEqual(len(self.asked), 5)
        self.say(kernel, "Tell me about the pills, please.")  # the owner again, in the same conversation
        self.assertIn("Wren", self.asked[-1].system)
        self.assertIn("- Takes their pills at nine.", self.asked[-1].system)

    def test_a_body_that_cannot_tell_voices_apart_still_gives_its_person_their_memory(self):
        kernel = self.remembered("Their name is Wren.")
        self.say(kernel, "What's my name?", speaker="unknown")  # no voiceprint enrolled: every voice is unknown
        self.assertIn("Wren", self.asked[-1].system)
        self.assertIn("Wren", self.say(kernel, "What do you remember about me?", speaker="unknown"))

    def test_a_guest_s_turn_holds_none_of_what_was_said_with_memory_in_reach_and_all_of_their_own(self):
        kernel = self.remembered("Their name is Wren.", "Takes their pills at nine.")
        self.assertIn("at nine", self.say(kernel, "What do you remember about me?"))  # read back to the owner
        self.say(kernel, "Is it time for my tablets yet?")  # answered with the records in the prompt
        self.say(kernel, "My name is Ada, I'm visiting.", speaker="guest")
        self.say(kernel, "What did you just tell them?", speaker="guest")
        context = self.asked[-1].context
        told = self.asked[-1].system + "".join(m["content"] for m in context)
        for secret in ("Wren", "at nine", "tablets", "Reply 1."):  # the read-back, the owner's line, the answer to it
            self.assertNotIn(secret, told)
        # A guest is remembered for one conversation: their own lines and the answers to them, in full.
        self.assertEqual([m["role"] for m in context], ["user", "assistant", "user"])
        self.assertIn("My name is Ada, I'm visiting.", context[0]["content"])
        self.assertEqual(json.loads(context[1]["content"])["reply"], "Reply 2.")

    def told(self) -> str:
        """All the model was shown on the last turn."""
        return self.asked[-1].system + "".join(m["content"] for m in self.asked[-1].context)

    def test_a_guest_s_turn_holds_no_lookup_but_a_guest_s_and_the_owner_s_is_there_when_they_speak_next(self):
        pages = {"Mira": ["Mira Vale: a singer from Lisbon."], "Odo": ["Odo Kest: a baker from Porto."]}
        kernel = self.kernel(search=lambda query: next(page for name, page in pages.items() if name in query))
        for asker in ("owner", "unknown"):  # a lookup for a voice nobody placed may be the owner's
            self.say(kernel, "Who is Mira Vale?", speaker=asker)
            self.assertIn("Lisbon", self.told())
            for line in ("What did Mira Vale record?", "When was that?"):  # it names the topic; it would keep the card
                self.say(kernel, line, speaker="guest")
                self.assertNotIn("Lisbon", self.told(), line)
                self.assertNotIn("[Notes on", self.told(), line)
            self.say(kernel, "What did Mira Vale record?", speaker=asker)
            self.assertIn("Lisbon", self.told())
        self.say(kernel, "Who is Odo Kest?", speaker="guest")
        self.assertIn("Porto", self.told())
        kernel = self.kernel()  # and across a restart
        self.say(kernel, "What does Odo Kest bake?", speaker="guest")
        self.assertIn("Porto", self.told())

    def test_notes_a_body_sent_are_not_shown_to_a_guest_since_it_does_not_say_who_asked(self):
        kernel = self.kernel()
        self.say(kernel, "Hello Sage.", speaker="guest")  # the last voice heard is no sign of who asked for the song
        kernel.event("reachy", {"kind": "notes", "topic": "Pulse", "passages": ["Pulse: recorded in Lisbon."]})
        self.say(kernel, "Where was Pulse recorded?", speaker="guest")
        self.assertNotIn("Lisbon", self.told())
        self.say(kernel, "Where was Pulse recorded?")
        self.assertIn("Lisbon", self.told())

    def test_notes_of_a_checkpoint_that_does_not_say_whose_they_are_open_and_are_not_a_guest_s(self):
        old = policy.encode(policy.take_notes(Companion(), "reachy", "Pulse", ("Pulse: recorded in Lisbon.",))[0])
        old.pop("notes_guest", None)
        for speaker, shown in (("guest", False), ("owner", True), ("unknown", True)):
            state = policy.submit(policy.decode(json.loads(json.dumps(old))), "reachy", "r1", "Where was Pulse recorded?",
                                  {}, False, speaker=speaker)[0]
            self.assertEqual("Lisbon" in policy.compile_prompt(state, "reachy", BODY).context[-1]["content"], shown, speaker)

    def test_a_guest_s_turn_holds_what_the_body_saw_and_not_what_it_said_or_did_on_its_own(self):
        """An aside names the song looked up ("That's Pulse by Mira Vale.") or calls the owner by name."""
        kernel = self.kernel()
        self.say(kernel, "Hello Sage.")
        for act in ({"what": "aside", "said": "That's Pulse by Mira Vale."}, {"what": "saw", "input": "A red mug."}):
            kernel.event("reachy", {"kind": "acted", "act_id": act["what"], "origin": "reflex", "status": "done", **act})
        for line in ("What do you see?", "What did you just say?"):  # the second reads the acts from the first's exchange
            self.say(kernel, line, speaker="guest")
            self.assertNotIn("Pulse", self.told(), line)
            self.assertIn("A red mug.", self.told(), line)
        self.say(kernel, "What was that song?")
        self.assertIn("That's Pulse by Mira Vale.", self.told())

    def test_what_a_guest_said_reaches_the_owner_s_turn_as_a_guest_s_and_never_as_their_own_line(self):
        kernel = self.remembered("Their name is Wren.")
        self.say(kernel, "Hello Sage.")
        self.say(kernel, "My name is Ada, I'm visiting.", speaker="guest")
        self.say(kernel, "Who was that?")
        context = self.asked[-1].context
        self.assertEqual([m["role"] for m in context], ["user", "assistant", "tool", "user"])  # the owner's own in full
        self.assertEqual(context[2]["content"], '(a guest) they said "My name is Ada, I\'m visiting."; you said "Reply 2."')
        self.assertTrue(all("Ada" not in m["content"] for m in context if m["role"] != "tool"))
        self.assertEqual(Journal(kernel.journal.path).state.exchanges, kernel.state.exchanges)  # kept across a restart

    def test_a_guest_cut_off_mid_reply_is_still_the_guest_s_exchange(self):
        state = policy.submit(Companion(), "reachy", "g1", "My name is Ada.", {}, False, addressed=True, speaker="guest")[0]
        state = policy.report_turn(state, "reachy", "g1", None, "interrupted", "Hello A", None, {})[0]
        state = policy.submit(state, "reachy", "o1", "Who was that?", {}, False, addressed=True, speaker="owner")[0]
        self.assertEqual([m["role"] for m in policy.compile_prompt(state, "reachy", BODY).context], ["tool", "user"])

    def test_a_body_that_marks_no_voice_keeps_every_exchange_in_every_turn_as_before(self):
        kernel = self.remembered("Takes their pills at nine.")
        self.say(kernel, "What do you remember about me?", speaker="unknown")
        self.say(kernel, "Is it time for my tablets yet?", speaker="unknown")
        self.say(kernel, "Thanks.", speaker="unknown")
        context = self.asked[-1].context
        self.assertEqual([m["role"] for m in context], ["user", "assistant"] * 2 + ["user"])
        self.assertIn("at nine", context[1]["content"])


class OwnerCommand(Home):
    def run_memory(self, *args, directory=None):
        out = []
        code = memory(list(args), str(directory or self.dir), out.append)
        return code, "\n".join(out)

    def test_list_shows_each_record_with_the_line_it_came_from(self):
        kernel = self.kernel()
        self.writes = lambda prompt: {"operations": [{"op": "add", "kind": "like",
                                                      "from": cited(prompt, "I like oolong tea.")}]}
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        code, out = self.run_memory("list")
        self.assertEqual(code, 0)
        self.assertRegex(out, r'1\s+owner\s+like\s+\S+\s+I like oolong tea\.\s+<- line \d+: "I like oolong tea\."')

    def test_add_edit_and_forget_reach_a_running_kernel_and_are_journaled_as_the_owner_s(self):
        kernel = self.kernel()
        self.say(kernel, "Hello Sage.")
        self.assertEqual(self.run_memory("add", "Their name is  Wren.")[0], 0)
        self.assertEqual(self.say(kernel, "Hello again."), "Reply 2.")  # the kernel's next row does not collide
        self.assertIn("- Their name is Wren.", self.asked[-1].system)
        self.assertEqual(self.run_memory("edit", "1", "Their name is Ada.")[0], 0)
        self.say(kernel, "And again.")
        self.assertIn("- Their name is Ada.", self.asked[-1].system)
        self.assertNotIn("Wren", self.asked[-1].system)
        self.assertEqual(self.run_memory("forget", "1")[0], 0)
        self.say(kernel, "Once more.")
        self.assertNotIn("Ada", self.asked[-1].system)  # a forgotten record never appears again
        self.assertEqual(Journal(kernel.journal.path).state.facts, ())  # nor after a restart
        self.assertEqual([source for source, _ in self.rows(kernel, "remember") + self.rows(kernel, "forget")], ["owner"] * 3)
        self.assertEqual(len(kernel.state.exchanges), 4)  # the owner's change touched nothing else

    def test_a_wrong_id_wrong_words_or_a_wrong_folder_change_nothing(self):
        self.kernel()
        self.assertEqual(self.run_memory("forget", "7")[0], 1)
        self.assertEqual(self.run_memory("edit", "one", "x")[0], 1)
        self.assertEqual(self.run_memory("frobnicate")[0], 2)
        self.assertEqual(self.run_memory()[0], 2)
        empty = self.dir / "elsewhere"
        empty.mkdir()
        code, out = self.run_memory("list", directory=empty)
        self.assertEqual((code, list(empty.iterdir())), (1, []))  # never makes a journal where there was none
        self.assertIn(str(empty), out)

    def test_a_record_the_owner_edits_becomes_the_owner_s(self):
        kernel = self.kernel()
        with kernel.lock:
            unplaced = record(1, "Their name is Wren.", who="unknown")
            kernel._commit(replace(kernel.state, facts=(unplaced,)), (policy.Row("remember", "writer", None, unplaced),))
        self.assertEqual(self.run_memory("edit", "1", "Their name is Wren.")[0], 0)
        self.assertEqual([(r["who"], r["text"]) for r in Journal(kernel.journal.path).state.facts],
                         [("owner", "Their name is Wren.")])

    def test_the_command_runs_as_python_m_sage_memory_on_the_folder_the_environment_names(self):
        kernel = self.kernel()
        with kernel.lock:
            kernel._commit(*policy.amend(kernel.state, "add", 1.0, text="Likes oolong tea."))
        env = {key: value for key, value in os.environ.items() if not key.startswith("SAGE_")}
        done = subprocess.run([sys.executable, "-m", "sage", "memory", "list"], cwd=ROOT, capture_output=True, text=True,
                              env={**env, "SAGE_STATE_DIR": str(self.dir)}, timeout=30, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Likes oolong tea.", done.stdout)


class WriterProvider(unittest.TestCase):
    """sage.adapters.model.writer: the local model's call for memory, which a turn can end at once."""

    def serve(self, answer, raw=None, hold=False):
        """An Ollama that streams `answer` and its done chunk; or the bytes `raw` and no more (`hold`: then waits)."""
        test, self.requests, self.release = self, [], threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                test.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if answer is None:
                    test.release.wait(10)  # a model still reading its prompt: no byte yet
                    return
                self.send_response(200)
                self.end_headers()
                if raw:
                    self.wfile.write(raw)
                for piece, done in ((answer[:5], False), (answer[5:], False), ("", True))[:None if raw is None else 0]:
                    self.wfile.write(json.dumps({"message": {"content": piece}, "done": done}).encode() + b"\n")
                if hold:
                    self.wfile.flush()
                    test.release.wait(10)  # a model still writing its answer

            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(lambda: (self.release.set(), server.shutdown(), server.server_close()))
        return f"http://127.0.0.1:{server.server_port}"

    def test_it_asks_the_local_model_for_the_writer_s_json_with_the_talking_model_s_context_size(self):
        prompt = policy.writer_prompt((), [(7, "owner", "I like oolong tea.", "Noted.")])
        heard = []
        answer = model.writer(self.serve('{"operations": []}'), "qwen3:4b")(prompt, heard.append)
        self.assertEqual((answer, "".join(heard)), ('{"operations": []}',) * 2)
        sent, = self.requests
        self.assertEqual((sent["messages"], sent["format"], sent["think"]), (prompt.messages(), prompt.format, False))
        self.assertEqual(sent["options"]["num_ctx"], model.OPTIONS["num_ctx"])  # another size reloads the model
        self.assertEqual(sent["format"]["properties"]["operations"]["maxItems"], policy.MAX_OPS)

    def test_hanging_up_ends_a_call_still_waiting_for_its_first_piece(self):
        write, failed = model.writer(self.serve(None), "qwen3:4b"), []

        def call():
            try:
                write(policy.writer_prompt((), [(7, "owner", "I like oolong tea.", "")]), lambda piece: None)
            except OSError as error:
                failed.append(error)
        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        self.assertTrue(until(lambda: self.requests))
        began = time.monotonic()
        write.hang_up()
        thread.join(5)
        self.assertEqual((len(failed), thread.is_alive()), (1, False))
        self.assertLess(time.monotonic() - began, 2)

    def test_a_stream_that_is_cut_malformed_or_over_before_its_done_chunk_is_a_failed_call_never_an_answer(self):
        prompt = policy.writer_prompt((), [(7, "owner", "I like oolong tea.", "")])
        piece = json.dumps({"message": {"content": '{"operations": []}'}, "done": False}).encode() + b"\n"
        for raw in (piece,  # the whole answer, and the server gone before it said so
                    piece[:40],  # cut inside a chunk
                    piece + b"<html>bad gateway</html>\n", piece + b"[]\n", b""):
            heard = []
            with self.assertRaises(OSError, msg=raw):
                model.writer(self.serve("", raw=raw), "qwen3:4b")(prompt, heard.append)

    def test_hanging_up_mid_answer_fails_the_call_at_once_with_what_came_so_far_thrown_away(self):
        piece = json.dumps({"message": {"content": '{"operations": ['}, "done": False}).encode() + b"\n"
        write, heard, ended = model.writer(self.serve("", raw=piece, hold=True), "qwen3:4b"), [], []

        def call():
            try:
                ended.append(write(policy.writer_prompt((), [(7, "owner", "I like oolong tea.", "")]), heard.append))
            except OSError as error:
                ended.append(error)
        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        self.assertTrue(until(lambda: heard))
        began = time.monotonic()
        write.hang_up()
        thread.join(5)
        self.assertLess(time.monotonic() - began, 2)
        self.assertIsInstance(ended[0], OSError)

    def test_the_writer_is_never_a_remote_model_over_plain_http(self):
        with self.assertRaises(ValueError):
            model.writer("http://models.example", "qwen3:4b")


class OfflineScore(Home):
    """evals/memory.py: counts on a journal, and the writer on scripted conversations; never a heard line."""

    def test_sessions_counts_conversations_under_the_kernel_s_rule_and_the_writer_s_share(self):
        from evals import memory as scored
        kernel = self.kernel(write=None)
        for n in range(3):
            self.say(kernel, f"Line {n} of the first talk.")
            self.clock.now += 10
        self.say(kernel, "And now the weather.", addressed=False, speaker="unknown")
        self.clock.now += 400
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")
        self.clock.now += 400
        self.say(kernel, "The evening news.", addressed=False, speaker="unknown")
        got = scored.sessions(scored.heard(kernel.journal.path))
        self.assertEqual((got["heard_lines"], got["said_to_sage"], got["writer_lines"], got["writer_calls"]), (6, 4, 3, 1))
        self.assertEqual(got["rule"], {"conversations": 2, "median": 3, "p90": 3, "longest": 3, "closed_at_cap": 0, "one_line": 1})
        self.assertEqual(got["pauses_over_all_lines"]["conversations"], 3)
        self.assertEqual(scored.conversations(range(100), 300, 40), [40, 40, 20])
        self.assertNotIn("Tomas", json.dumps(got))

    def test_the_writer_s_score_counts_what_was_kept_through_the_kernel_s_own_checks(self):
        from evals import memory as scored
        cases = json.loads(scored.SCRIPTED.read_text())["cases"]
        self.assertGreaterEqual(len(cases), 15)
        nothing = scored.score(lambda prompt, heard: json.dumps({"operations": []}), cases)
        # A writer that does nothing keeps nothing, and leaves the two records a line corrected or called off.
        self.assertEqual((nothing["kept"], nothing["wrong"], nothing["passes"]), (0, 2, False))

        def everything(prompt, heard):  # a writer that keeps every line it was shown, word for word
            shown = re.findall(r"^\[(\d+)\] (.+)$", prompt.context[-1]["content"].split(policy.WRITER["writer_said"])[1], re.MULTILINE)
            return json.dumps({"operations": [{"op": "add", "kind": "person", "from": int(n)}
                                              for n, _ in shown]})
        greedy = scored.score(everything, cases)
        self.assertGreater(greedy["kept"], 0)
        self.assertGreater(greedy["wrong"], 0)  # it kept the small talk
        shown = []  # and even it was shown nothing of the TV's, a guest's or a half-heard line
        scored.score(lambda prompt, heard: shown.append(prompt.context[-1]["content"]) or "{}", cases)
        self.assertFalse(any(word in text for text in shown for word in ("Lena", "Tomas", "spare key")))

    def test_the_gate_s_replay_knows_the_body_s_name(self):
        from evals import memory as scored
        lines = [(n * 100.0, {"text": text, "replied": None}) for n, text in enumerate((
            f"The weather is nice, {policy.NAME}.", f"That is {policy.NAME}'s chair.", "The weather is nice."))]
        replayed = scored.gated(lines)
        if replayed is None:
            self.skipTest("the body's gate is not in the kernel's image")
        self.assertEqual([body["addressed"] for _, body in replayed], [True, True, False])


if __name__ == "__main__":
    unittest.main()
