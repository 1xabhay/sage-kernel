"""Memory (2026-12-20): a conversation ends, the kernel keeps what the person said to Sage, word for word, and the next
conversation starts from a short block of it. No model writes, picks or sums up any of it. Every line is invented, and
every journal is a throwaway one."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sage import manifest, policy
from sage.__main__ import memory, remembers
from sage.journal import Journal
from sage.kernel import Kernel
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
    return record(id, text, **{"kind": "said", **more})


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


class Home(unittest.TestCase):
    """A kernel on a throwaway journal, a clock the test moves, and a scripted model."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.clock, self.asked, self.n = Clock(), [], 0

    def kernel(self, **options):
        def decide(prompt, heard):
            self.asked.append(prompt)
            return json.dumps({"reply": f"Reply {len(self.asked)}."})
        kernel = Kernel(Journal(self.dir / "kernel.sqlite3"), decide, clock=self.clock, **options)
        for body in ("reachy", "mac"):
            kernel.hello(body, {"protocols": [1], "manifest": VOICE})
        return kernel

    def say(self, kernel, text, speaker="owner", addressed=True, input=SURE, on="reachy"):
        """The body `on` hears `text`; its turn's reply, once the turn is over."""
        self.n += 1
        kernel.buckets.clear()  # forty lines in a second are a test's, not a flood
        kernel.event(on, {"kind": "submitted", "turn_id": f"t{self.n}", "text": text, "input": input},
                     addressed=addressed, speaker=speaker)
        until(lambda: policy.lane(kernel.state, on).status != "active")
        return next((e["text"] for e in kernel.effects(on, 0, 0, 0)["effects"]
                     if e["kind"] == "reply" and e["turn_id"] == f"t{self.n}"), "")

    def later(self, kernel, seconds=policy.SESSION_IDLE_S + 1):
        """`seconds` pass with nothing said, and the kernel's own clock ticks once."""
        self.clock.now += seconds
        kernel.tick()

    def rows(self, kernel, kind):
        with closing(sqlite3.connect(kernel.journal.path)) as connection:
            return [(source, json.loads(body)) for source, body in connection.execute(
                "SELECT source, body FROM journal WHERE kind = ? ORDER BY sequence", (kind,))]

    def texts(self, kernel):
        return [r["text"] for r in kernel.state.facts]

    def told(self) -> str:
        """All the model was shown on the last turn."""
        return self.asked[-1].system + "".join(m["content"] for m in self.asked[-1].context)

    def block(self) -> str:
        """What the last system prompt said is remembered."""
        return self.asked[-1].system.partition(policy.MEMORY)[2]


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
        self.assertEqual(kernel.state.facts, ())  # a conversation is remembered once it is over

    def test_a_typed_line_is_said_to_it(self):
        kernel = self.kernel()
        self.say(kernel, "My name is Wren.", addressed=False, speaker="unknown", input={"medium": "text"})
        self.assertEqual(kernel.state.said, 1)

    def test_the_idle_time_is_a_setting(self):
        kernel = self.kernel(idle_s=30)
        self.say(kernel, "Hello Sage.")
        self.later(kernel, 31)
        self.assertEqual(len(self.rows(kernel, "session")), 1)


class InTheirOwnWords(Home):
    """After a conversation the kernel keeps the person's lines, so nothing can be made up (real runs, qwen3:4b-instruct,
    2026-12-20: as the writer of memory the model kept "likes coffee in the morning", which Sage had asked about; picking
    lines, it left out "My name is Maya.")."""

    def kept(self, *lines, **marks):
        kernel = self.kernel()
        for line in lines:
            self.clock.now += 5
            self.say(kernel, line, **marks)
        self.later(kernel)
        return self.texts(kernel)

    def test_what_they_said_is_kept_word_for_word_after_the_conversation_and_is_in_the_next_one_s_prompt(self):
        kernel = self.kernel(tz=UTC)
        self.say(kernel, "My sister visits on Friday.")
        self.assertEqual(kernel.state.facts, ())  # nothing mid-conversation
        said_at = self.clock.now
        self.later(kernel)
        kept, = kernel.state.facts
        self.assertEqual((kept["who"], kept["kind"], kept["text"], kept["at"]), ("owner", "said", "My sister visits on Friday.", said_at))
        self.assertEqual(kernel.journal.line(kept["from"]), "My sister visits on Friday.")
        self.assertEqual([source for source, _ in self.rows(kernel, "remember")], ["kernel"])
        self.say(kernel, "Good morning.")
        self.assertIn('\n- They said today: "My sister visits on Friday."', self.block())
        self.assertEqual(len(self.asked), 2)  # a model call for each line answered, and none for memory

    def test_a_question_an_order_a_greeting_and_a_remark_to_sage_tell_nothing(self):
        self.assertEqual(self.kept("Do you like coffee?", "Good morning, Sage.", "Turn the music off.", "Thanks.", "Okay.",
                                   "What's the weather like", "Can you remind me to call Ann?", "You're funny.", "Tell me a joke."), [])

    def test_what_tells_something_is_kept_without_the_sentences_beside_it_that_do_not(self):
        self.assertEqual(self.kept("Hey Sage, my name is Maya.", "I like oolong tea. What about you?", "Remember, I take my pills at nine.",
                                   "When I was ten we moved to Porto.", "Milk, eggs, bread."),
                         ["Hey Sage, my name is Maya.", "I like oolong tea.", "Remember, I take my pills at nine.",
                          "When I was ten we moved to Porto.", "Milk, eggs, bread."])

    def test_only_a_line_said_to_sage_clearly_and_by_no_guest_is_kept(self):
        kernel = self.kernel()
        self.say(kernel, "I work at the bakery on Mill Lane.")
        self.say(kernel, "My name is Lena, from the show.", addressed=False, speaker="unknown")  # the TV (s6)
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")  # a guest (s7)
        self.say(kernel, "I keep the spare key under the", input={"medium": "speech", "confidence": 0.4})  # misheard (s8)
        self.say(kernel, "The cat is called Biscuit.", speaker="unknown")
        self.later(kernel)
        self.assertEqual([(r["who"], r["text"]) for r in kernel.state.facts],
                         [("owner", "I work at the bakery on Mill Lane."), ("unknown", "The cat is called Biscuit.")])
        self.say(kernel, "Hello again.")
        self.assertNotIn("Tomas", self.told())  # a guest lasts one conversation

    def test_the_same_line_is_kept_once_at_its_newest_time_and_a_voice_it_could_not_place_changes_no_line_of_the_owner_s(self):
        kernel = self.kernel()
        for speaker, kept in (("owner", ("owner", 1000.0)), ("unknown", ("owner", 1000.0)), ("owner", ("owner", 1000.0 + 2 * 301))):
            self.say(kernel, "My name is Wren.", speaker=speaker)
            self.later(kernel)
            self.assertEqual([(r["id"], r["who"], r["at"]) for r in kernel.state.facts], [(1, *kept)])

    def test_a_conversation_with_nothing_to_keep_is_read_once(self):
        kernel = self.kernel()
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")
        self.later(kernel)
        self.assertEqual((kernel.state.facts, kernel.state.due), ((), 0))
        self.assertGreater(kernel.state.cursor, 0)
        self.assertEqual(len(self.rows(kernel, "written")), 1)

    def test_a_line_said_after_the_quiet_is_answered_with_what_was_said_before_it_even_if_no_tick_ran(self):
        kernel = self.kernel()
        self.say(kernel, "My sister visits on Friday.")
        self.clock.now += policy.SESSION_IDLE_S + 1
        self.say(kernel, "Hello again.")
        self.assertIn("My sister visits on Friday.", self.block())

    def test_past_the_most_it_holds_the_oldest_line_goes_and_the_name_and_notes_stay(self):
        facts = (record(1, "Likes oolong tea."), quoted(2, "My name is Wren.", name="Wren"),
                 *(quoted(n, f"I have bees in hive {n}.", at=float(n)) for n in range(3, policy.MAX_RECORDS + 1)))
        state, rows = policy.written(Companion(facts=facts, due=1), 9, [(5, "owner", "I moved to Porto.", "", 5000.0)])
        self.assertEqual(len(state.facts), policy.MAX_RECORDS)
        self.assertEqual([r["id"] for r in state.facts[:3]], [1, 2, 4])
        self.assertEqual([row.body for row in rows if row.kind == "forget"], [{"id": 3, "why": "full"}])

    def test_every_memory_the_benchmark_asks_for_is_kept_and_reaches_the_prompt_or_the_kernel_s_answer(self):
        """evals/memory_bench.json without a model: what is left to the model is to read it."""
        from evals import memory_bench as bench
        for case in bench.FIXTURE["cases"] + bench.INVENTED["cases"]:
            kernel, start = self.kernel(tz=UTC), None
            for kind, step, at in ((kind, step, session["at"]) for session in case["sessions"]
                                   for kind, step in bench.scripted({"sessions": [session]})):
                moment = datetime.fromisoformat(at).replace(tzinfo=UTC).timestamp()
                if moment > self.clock.now:
                    self.clock.now = moment
                    kernel.tick()
                self.clock.now += 6
                if kind == "probe" and start is None:
                    start = self.texts(kernel)
                marks = bench.marks(step)
                said = self.say(kernel, bench.text(step), speaker=marks["Sage-Speaker"], addressed=marks["Sage-Addressed"] == "1",
                                input={**SURE, **({"confidence": step["confidence"]} if "confidence" in step else {})})
                if kind == "probe":
                    reached = self.told() + said
                    with self.subTest(case=case["name"], asked=step["text"]):
                        groups = case.get("keep", ())
                        self.assertTrue(any(all(bench.has(reached, [word]) for word in group) for group in groups) or not groups)
                        if case["ability"] not in ("single_session", "abstention") and "same sitting" not in case["name"]:
                            for group in groups:
                                self.assertTrue(any(all(bench.has(text, [word]) for word in group) for text in start))
            self.clock.now = 1000.0
            (self.dir / "kernel.sqlite3").unlink()


class MemoryOff(Home):
    """Someone who turned memory off is not remembered, then or later."""

    def test_nothing_is_kept_and_nothing_from_that_time_is_picked_up_when_it_is_on_again(self):
        kernel = self.kernel(remembers=False)
        self.say(kernel, "My sister visits on Friday.")
        self.later(kernel)
        self.assertEqual(len(self.rows(kernel, "session")), 1)  # a conversation still ends
        self.say(kernel, "I keep bees.")  # and this one is open when memory comes back
        self.assertEqual((kernel.state.facts, self.rows(kernel, "remember"), kernel.state.due), ((), [], 0))
        kernel = self.kernel()
        self.later(kernel)
        self.assertEqual(kernel.state.facts, ())
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        self.assertEqual(self.texts(kernel), ["I like oolong tea."])

    def test_a_conversation_not_yet_read_when_it_is_turned_off_is_never_read_and_what_was_kept_stays(self):
        kernel = self.kernel()
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        self.say(kernel, "I keep bees.")
        for on in (False, True):
            kernel = self.kernel(remembers=on)
            self.later(kernel)
            self.assertEqual(self.texts(kernel), ["I like oolong tea."])

    def test_a_kernel_from_before_that_left_conversations_unread_owes_none_of_them(self):
        kernel = self.kernel()
        self.say(kernel, "I keep bees.")
        with kernel.lock:
            kernel._commit(*policy._close(kernel.state, "idle"))
        self.assertEqual(kernel.state.due, 1)  # SAGE_WRITER_MODEL=off ended conversations and only counted them
        self.kernel(remembers=False)
        kernel = self.kernel()
        self.later(kernel)
        self.assertEqual((kernel.state.due, kernel.state.facts), (0, ()))

    def test_either_setting_turns_it_off_and_a_word_it_does_not_know_does_too(self):
        for env, on in (({}, True), ({"SAGE_MEMORY": ""}, True), ({"SAGE_MEMORY": "on"}, True), ({"SAGE_MEMORY": "off"}, False),
                        ({"SAGE_MEMORY": " OFF "}, False), ({"SAGE_MEMORY": "0"}, False), ({"SAGE_WRITER_MODEL": "off"}, False),
                        ({"SAGE_WRITER_MODEL": "Off"}, False), ({"SAGE_MEMORY": "on", "SAGE_WRITER_MODEL": "off"}, False),
                        ({"SAGE_WRITER_MODEL": "another-model"}, True)):
            self.assertEqual(remembers(env), on, env)


class ManyWeeks(unittest.TestCase):
    def test_after_a_thousand_lines_over_months_the_one_asked_for_is_found_and_its_correction_is_read_first(self):
        day, places = 86400.0, ("the bakery", "the harbour", "the old mill", "the library", "the market")
        facts = [quoted(n, f"I walked past {places[n % 5]} number {n} and it was quiet.", at=n * day / 10) for n in range(1, 1200)]
        for at, text in ((40, "My brother Anselm lives in Tromso."), (41, "I take my coffee with two sugars."), (90, "I'm allergic to walnuts."),
                         (100, "I've stopped that, I take my coffee with oat milk now."), (110, "My brother moved, he lives in Bergen now.")):
            facts.append(quoted(len(facts) + 1, text, at=at * day + 1))
        for line, first, then in (("Where does my brother live?", "Bergen", "Tromso"), ("How do I take my coffee?", "oat milk", "two sugars"),
                                  ("What am I allergic to?", "walnuts", "")):
            state = policy.submit(Companion(facts=tuple(facts)), "reachy", "r1", line, {}, False)[0]
            began = time.monotonic()
            rode = policy._recalled(state, datetime.fromtimestamp(130 * day, UTC))
            self.assertLess(time.monotonic() - began, 1, line)
            self.assertIn(first, rode)
            self.assertLess(rode.index(first), rode.index(then) if then else len(rode))


class TheNextMorning(Home):
    """The use it is for (2026-12-20): at night someone tells the Mac what they have to buy, a list in two breaths, and
    tomorrow's plan. In the morning Sage, in any of its bodies, has all of it, and knows which day it is."""
    NIGHT = datetime(2027, 3, 8, 21, 30, tzinfo=UTC).timestamp()  # a Monday
    LIST = ("red lentils", "carrots", "celery", "leeks", "garlic", "cumin", "tomatoes", "lemons")
    SAID = ("I have to buy groceries tonight or in the morning.", "For the lentil soup I need red lentils, carrots, celery, leeks,",
            "garlic, cumin, a tin of tomatoes, and lemons.", "And I'm meeting my friends for climbing tomorrow.")

    def night(self, *extra):
        self.clock.now = self.NIGHT
        kernel = self.kernel(tz=UTC)
        for line in (*self.SAID, *extra):
            self.clock.now += 8
            self.say(kernel, line, on="mac")
        return kernel

    def test_a_good_morning_from_another_body_has_all_of_last_night_with_when(self):
        kernel = self.night()
        self.later(kernel, 10 * 3600)
        self.say(kernel, "Good morning.")
        block = self.block()
        self.assertIn("\n- They said last night: ", block)
        for line in self.SAID:
            self.assertIn(f'"{line}"', block)
        self.assertLessEqual(len(policy.MEMORY + block), policy.RECALL_CHARS + len(policy.NO_NAME) + 1)
        with kernel.lock:
            greeting = policy.start_proactive(kernel.state, "reachy", "k1", "greet")[0]
        today = datetime.fromtimestamp(self.clock.now, UTC)
        self.assertIn(self.SAID[3], policy.compile_prompt(greeting, "reachy", BODY, today).system)  # and on coming into view

    def test_a_greeting_that_starts_as_the_conversation_closes_knows_it_and_loses_none_of_it(self):
        kernel = self.night()
        self.clock.now += 10 * 3600
        kernel.greet_for = "reachy"
        kernel.tick()
        self.assertTrue(until(lambda: len(self.asked) > len(self.SAID)))
        self.assertIn(self.SAID[3], self.block())
        self.assertEqual(self.texts(kernel), list(self.SAID))

    def test_asked_for_the_list_every_thing_on_it_is_there_however_much_else_was_said(self):
        small = [f"The kettle was slow again today, for the {n}th time this week." for n in range(4, 14)]
        for extra in ((), small):
            (self.dir / "kernel.sqlite3").unlink(missing_ok=True)
            kernel = self.night(*extra)
            self.later(kernel, 10 * 3600)
            for question in ("What do I need to buy?", "What was on my list?"):
                self.say(kernel, question)
                told = self.told()
                for thing in self.LIST:
                    self.assertIn(thing, told, question)

    def test_a_list_in_two_breaths_is_shown_in_the_order_said(self):
        kernel = self.night()
        for hours, question in ((10, "What do I need to buy?"), (7 * 24, "What was on my shopping list?")):
            self.later(kernel, hours * 3600)
            self.say(kernel, question)
            shown = self.block() if hours == 10 else self.told()
            places = [shown.index(thing) for thing in self.LIST[:6]]
            self.assertEqual(places, sorted(places), shown)

    def test_a_correction_said_at_once_is_still_shown_before_what_it_corrects(self):
        facts = (quoted(1, "My dentist is on Friday.", at=self.NIGHT), quoted(2, "No, Saturday.", at=self.NIGHT + 5),
                 quoted(3, "I need onions,", at=self.NIGHT + 600), quoted(4, "My sister called.", at=self.NIGHT + 900))
        shown = policy.recall(facts, datetime.fromtimestamp(self.NIGHT + 36000, UTC))
        self.assertLess(shown.index("Saturday"), shown.index("Friday"))
        self.assertLess(shown.index("sister"), shown.index("onions"))  # a comma, but minutes apart: two things said

    def test_a_list_in_one_long_breath_is_cut_where_it_only_stands_by_and_whole_where_it_is_asked_for(self):
        long = "For the lentil soup I need " + ", ".join(f"{thing} from the market" for thing in self.LIST) + "."
        self.assertGreater(len(long), policy.MAX_FACT)
        facts = (quoted(1, long, at=self.NIGHT), *(quoted(n, f"The kettle was slow again today, for the {n}th time this week.",
                                                          at=self.NIGHT + n) for n in range(2, 7)))
        today = datetime.fromtimestamp(self.NIGHT + 36000, UTC)
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What do I need to buy?", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY, today)
        self.assertNotIn("lemons", prompt.system)
        self.assertIn(f'"{long}"', prompt.context[-1]["content"])
        self.assertLessEqual(len(policy._recalled(state, today)), policy.RECALL_CHARS + 2)

    def test_tomorrow_said_last_night_is_told_as_today(self):
        kernel = self.night()
        self.later(kernel, 10 * 3600)
        self.say(kernel, "What am I doing today?")
        self.assertIn('They said last night: "And I\'m meeting my friends for climbing tomorrow." (that "tomorrow" means today)', self.told())
        self.later(kernel, 86400)
        self.say(kernel, "What was I doing with my friends?")
        self.assertIn('(that "tomorrow" means yesterday)', self.told())

    def test_a_week_later_nothing_of_it_is_offered_and_all_of_it_is_there_for_the_asking(self):
        kernel = self.night()
        self.later(kernel, 7 * 86400 + 10 * 3600)
        for line in ("Good morning.", "Good morning, Sage, how are you?"):
            self.say(kernel, line)
            for word in ("groceries", "lentil", "lemons", "climbing"):
                self.assertNotIn(word, self.told())
        self.assertEqual(self.texts(kernel), list(self.SAID))
        self.say(kernel, "What was on my shopping list?")
        for thing in self.LIST:
            self.assertIn(thing, self.asked[-1].context[-1]["content"])
        self.say(kernel, "Where did I go climbing?")
        self.assertIn(self.SAID[3], self.asked[-1].context[-1]["content"])

    def test_a_correction_is_read_before_what_it_corrects_and_comes_with_it_later_on(self):
        self.clock.now = self.NIGHT
        kernel = self.kernel(tz=UTC)
        for line in ("My sister visits on Friday.", "No, it's Saturday, not Friday.", "The kettle is slow."):
            self.clock.now += 8
            self.say(kernel, line)
        self.later(kernel)
        self.say(kernel, "Hello again.")
        self.assertLess(self.block().index("it's Saturday"), self.block().index("visits on Friday"))
        self.later(kernel, 8 * 86400)
        self.say(kernel, "Which day was my sister here?")
        line = self.asked[-1].context[-1]["content"]
        self.assertLess(line.index("it's Saturday"), line.index("visits on Friday"))


class WhatStaysTrue(unittest.TestCase):
    """2026-12-21, on 0.5.0: "She's vegetarian" was four days old and in no prompt when dinner was asked about, and a time
    that had changed came back beside the question without its change. Both were kept; neither was shown right."""
    DAY, NOON = 86400.0, datetime(2027, 3, 12, 12, 0, tzinfo=UTC)

    def facts(self, *told):
        return tuple(quoted(n, text, at=self.NOON.timestamp() - days * self.DAY + n) for n, (days, text) in enumerate(told, 1))

    def line(self, facts, asked):
        state = policy.submit(Companion(facts=facts), "reachy", "r1", asked, {}, False)[0]
        return policy.compile_prompt(state, "reachy", BODY, self.NOON).context[-1]["content"]

    def test_an_old_line_that_stays_true_is_in_the_block_when_there_is_room(self):
        for text in ("She's vegetarian, by the way.", "My son is allergic to cats.", "I can't stand coriander.", "Dad lives in Leeds.",
                     "I work at the harbour.", "My neighbour hates loud music.", "I never drink coffee after lunch.", "Our dog is afraid of thunder."):
            block = policy.recall(self.facts((9, text), (1, "I watched the rain.")), self.NOON)
            self.assertIn(f'"{text}"', block)
            self.assertLess(block.index("rain"), block.index(text))  # what was said lately is read first

    def test_an_old_plan_or_how_a_day_went_is_still_not_offered(self):
        for text in ("I have to buy groceries tonight.", "I love that we are going to the lake on Friday.", "Garlic, cumin, and lemons.",
                     "It was a long day at work and I'm tired.", "The kettle is slow today.", "I'm meeting my friends for climbing tomorrow."):
            self.assertNotIn(text, policy.recall(self.facts((4, text), (1, "I watched the rain.")), self.NOON))

    def test_what_stays_true_takes_at_most_its_shelf_of_the_room_of_what_was_said_lately(self):
        """Until 2026-12-23 what was said lately took all the room: after five days of small talk the block held none of
        what stays true (plans/long-horizon-memory.md §1). Now that has a shelf of its own, STANDING_CHARS, and no more."""
        lately = [(1, f"I fixed shelf number {n} and it is straight again, which took most of the hour.") for n in range(12)]
        liked = [(30 + n, f"I like {thing}.") for n, thing in enumerate(("oolong tea", "jazz", "long walks", "cold water", "rye bread"))]
        block = policy.recall(self.facts(*liked, *lately), self.NOON)
        shelf = [line for line in block.splitlines() if any(text in line for _, text in liked)]
        self.assertTrue(shelf)
        self.assertLessEqual(sum(len(line) + 1 for line in shelf), policy.STANDING_CHARS)
        self.assertIn("shelf number", block)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)

    def test_a_line_that_stays_true_is_keyed_by_what_it_is_about(self):
        for text, key in (("I'm vegetarian, no meat at all.", "diet"), ("I don't drink alcohol at all.", "diet"),
                          ("I'm allergic to peanuts.", "allergy:peanuts"), ("I live in Fishtown with my cat.", "home"),
                          ("I moved to Leeds for the new job.", "home"), ("I work nights driving the bus.", "work"),
                          ("I work at the city library.", "work"), ("My birthday is in May.", "birthday"),
                          ("I love jazz on the radio.", "like:jazz"), ("My sister Odile works nights at the hospital.", "person:sister"),
                          ("My mom moved to Lisbon.", "person:mom"), ("Odile came over and we watched a film.", None),
                          ("I have to work tomorrow.", None), ("The oven at work broke.", None)):
            self.assertEqual(policy._slot(text), key, text)

    def test_weeks_of_small_talk_that_shares_their_words_never_push_out_what_stays_true(self):
        told = ("I'm vegetarian, no meat at all.", "My sister Odile works nights at the hospital.", "I'm allergic to peanuts.")
        chat = ("Odile came over and we watched a film.", "I made a peanut-free curry with lentils.", "The hospital called about my checkup.",
                "The cat knocked a glass off the table.", "We walked around in the rain.")
        block = policy.recall(self.facts(*((56, text) for text in told), *((days, chat[days % 5]) for days in range(53, 0, -1)
                                                                          for _ in range(3))), self.NOON)
        for text in told:
            self.assertIn(text, block)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)

    def test_a_newer_line_on_the_same_topic_takes_its_place_and_one_that_only_shares_a_word_does_not(self):
        block = policy.recall(self.facts((50, "I live in Fishtown."), (30, "I moved to Leeds."), (20, "My sister Odile works nights."),
                                         (10, "Odile came over, we walked around Leeds."), (1, "I watched the rain.")), self.NOON)
        for text in ("I moved to Leeds.", "My sister Odile works nights."):
            self.assertIn(text, block)
        self.assertNotIn("Fishtown", block)

    def test_the_shelf_reads_allergy_and_diet_first_then_home_work_people_likes_oldest_first_within_each(self):
        """S2 (preregistered.md §31): newest first, the shelf filled with later small likes and lost the day-0 allergy."""
        facts = self.facts((50, "I love jazz on the radio."), (48, "My sister Odile works nights."), (40, "I live in Fishtown."),
                           (30, "I'm allergic to peanuts."), (45, "I'm allergic to cats."), (35, "I work at the library."),
                           (20, "I'm vegetarian."), (25, "I like rye bread."))
        self.assertEqual([r["text"] for r in policy._standing(facts)],
                         ["I'm allergic to cats.", "I'm allergic to peanuts.", "I'm vegetarian.", "I live in Fishtown.",
                          "I work at the library.", "My sister Odile works nights.", "I love jazz on the radio.", "I like rye bread."])

    def test_newer_likes_never_push_an_old_allergy_or_diet_off_the_shelf(self):
        likes = [(30 - n, f"I like {thing} a great deal, really.") for n, thing in
                 enumerate(("oolong", "jazz", "walks", "swimming", "bread", "chess", "films"))]
        block = policy.recall(self.facts((56, "I'm allergic to peanuts."), (55, "I'm vegetarian."), *likes, (1, "I watched the rain.")),
                              self.NOON)
        for text in ("I'm allergic to peanuts.", "I'm vegetarian.", "I watched the rain."):
            self.assertIn(text, block)

    def test_what_was_said_lately_keeps_two_places_however_full_the_shelf(self):
        told = [(40 + n, text) for n, text in enumerate(("I'm allergic to peanuts and to tree nuts.", "I'm vegetarian, no meat or fish.",
                                                          "I live in Fishtown near the river.", "I work at the city library.",
                                                          "My sister Odile works nights at the hospital."))]
        lately = [(1, f"I fixed shelf number {n} and it is straight again, though it took most of the long afternoon.") for n in range(3)]
        block = policy.recall(self.facts(*told, *lately), self.NOON)
        self.assertGreaterEqual(sum(f"shelf number {n} " in block for n in range(3)), 2, block)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)

    def test_food_asks_for_what_someone_does_not_eat_however_much_else_is_kept(self):
        lately = [(1, f"I fixed shelf number {n} and it is straight again, which took most of the hour.") for n in range(12)]
        for text in ("My aunt is vegan.", "Our guest is allergic to walnuts.", "He's vegetarian."):
            facts = self.facts((20, text), *lately)
            self.assertIn(text, policy.recall(facts, self.NOON))  # on its shelf since 2026-12-23, and still rides when asked
            for asked in ("Shall I cook a lamb stew?", "What could we have for dinner?", "Is fish a good idea?"):
                self.assertIn(text, self.line(facts, asked))
            self.assertNotIn(text, self.line(facts, "Is the shelf straight?"))

    def test_an_old_line_comes_with_the_newer_one_that_changes_it_even_when_the_block_has_that_too(self):
        for old, new, asked in (
                ("The plumber comes on Friday at ten.", "The plumber moved it, he comes at four now, not ten.", "When does the plumber come?"),
                ("My train leaves from platform two.", "They changed my train, it leaves from platform nine.", "Which platform is my train?"),
                ("Our choir sings in the old church.", "The choir sings in the school hall instead.", "Where does the choir sing?")):
            facts = self.facts((4, old), (2, new), (1, "I watched the rain."))
            self.assertIn(new, policy.recall(facts, self.NOON))
            line = self.line(facts, asked)
            self.assertIn(old, line)
            self.assertLess(line.index(policy.RECALLED), line.index(new))
            self.assertLess(line.index(new), line.index(old))
        self.assertIn("newest first", policy.RECALLED)

    def test_an_old_line_that_a_later_one_may_have_changed_is_not_offered_alone(self):
        for old, new in (("My brother lives in Tromso.", "My brother moved to Bergen."), ("I love running.", "I gave up running, my knee is bad."),
                         ("Dad works at the bakery.", "The bakery let dad go.")):
            facts = self.facts((40, old), (20, new), (1, "I watched the rain."))
            self.assertNotIn(old, policy.recall(facts, self.NOON))
            line = self.line(facts, f"Remember this? {old}")
            self.assertLess(line.rindex(new), line.rindex(f'"{old}"'))  # asked for, both, the later first

    def test_the_change_never_takes_the_place_of_another_line_that_still_holds(self):
        """The newest line like it is one the block has; the other order would then be in no prompt."""
        for old, still, new, asked in (
                ("The vet wants the cat to have one tablet a day.", "The vet also said the cat stays indoors until spring.",
                 "The vet called, the cat gets three tablets a day now.", "My cousin wants a pet for the weekend, so I'll lend them mine."),
                ("The dentist wants me to rinse twice a day.", "The dentist also said no toffee until the crown is in.",
                 "I saw the dentist again, and she's raised my rinses to four times a day.",
                 "My cousin wants to share a bag of toffees this weekend, so I'll say yes."),
                ("The coach wants me to stretch twice a day.", "The coach also said no swimming until the plaster is off.",
                 "I saw the coach again, and she's raised my stretches to four times a day.",
                 "My cousin wants a partner for a boat race this weekend, so I'll say yes.")):
            facts = self.facts((4, old), (3, still), (2, new), (1, "I watched the rain."))
            line = self.line(facts, asked)
            self.assertIn(old, line)
            for text in (new, still):
                self.assertIn(text, line)
            self.assertLess(line.index(new), line.index(old))

    def test_an_old_line_whose_newer_one_does_not_fit_stays_away(self):
        long = "The plumber moved it, he comes at four now, " + "and he will bring the long ladder and the other bag " * 12 + "too."
        line = self.line(self.facts((4, "The plumber comes on Friday at ten."), (3, long)), "When does the plumber come?")
        if "at ten" in line:
            self.assertIn("at four", line)
        self.assertLessEqual(len(line), policy.RECALL_CHARS + 400)

    def test_an_old_line_that_nothing_changed_rides_alone(self):
        line = self.line(self.facts((4, "The plumber comes on Friday at ten."), (1, "I watched the rain.")), "When does the plumber come?")
        self.assertIn("at ten", line)
        self.assertNotIn("rain", line)


class TheirName(Home):
    def asked_for(self, kernel, line="Do you know my name?", **marks):
        before = len(self.asked)
        said = self.say(kernel, line, **marks)
        self.assertEqual(len(self.asked), before, line)  # the kernel's own answer: never the model's guess
        return said

    def test_asked_for_a_name_it_was_not_told_it_says_so_and_asks(self):
        kernel = self.kernel()
        for line in ("Hey Sage, do you know my name?", "What's my name?", "What is my name?", "Who am I?", "What am I called?",
                     "Do you remember what I'm called?", "Tell me my name.", "Sage, what's my name again?"):
            self.assertIn(self.asked_for(kernel, line), ("I don't know your name yet. What should I call you?", "What should I call you?"))
        self.assertEqual(self.say(kernel, "Maya."), "Reply 1.")
        self.assertEqual(self.asked_for(kernel), "Your name is Maya.")  # in the same conversation
        self.later(kernel)
        self.say(kernel, "Hello again.")
        self.assertEqual(self.asked_for(kernel), "Your name is Maya.")  # and in the next

    def test_the_name_is_first_in_the_prompt_and_without_one_the_prompt_says_never_to_guess(self):
        kernel = self.kernel()
        self.say(kernel, "Hello Sage.")
        self.assertIn(policy.NO_NAME, self.block())
        self.say(kernel, "My name is Maya.")
        for n in range(10):
            self.clock.now += 5
            self.say(kernel, f"I had a long day at bakery number {n} on the far side of the town.")
        self.assertNotIn(policy.NO_NAME, self.block())
        self.later(kernel)
        self.say(kernel, "Hello again.")
        self.assertTrue(self.block().startswith("\n- Their name is Maya."), self.block())

    def test_a_name_is_read_where_it_is_told_and_nowhere_else(self):
        for line, name in (("Hi Sage, my name is Maya.", "Maya"), ("my name is maya", "Maya"), ("Call me Abhay.", "Abhay"),
                           ("I'm called Rafael.", "Rafael"), ("My name is Ana Maria Lopez and I paint.", "Ana Maria Lopez"),
                           ("Hi, I'm Maya.", "Maya"), ("Hi, I'm tired.", ""), ("I'm tired.", ""), ("I'm Maya.", ""), ("Call me later.", ""),
                           ("My name is not important.", ""), ("My sister's name is Odile.", ""), ("Don't call me Sam.", ""),
                           ("The cat's name is Biscuit.", "")):
            self.assertEqual(policy._told_name(line, known=False), name, line)
        self.assertEqual(policy._told_name("Hi, I'm French."), "")  # once a name is known, only a plain telling changes it

    def test_a_corrected_name_wins_also_of_one_half_heard(self):
        for first in ({"text": "My name is Soren.", "input": SURE}, {"text": "my name is uh soren", "input": {**SURE, "confidence": 0.6}}):
            (self.dir / "kernel.sqlite3").unlink(missing_ok=True)
            kernel = self.kernel()
            self.say(kernel, **first)
            self.say(kernel, "No, it is Sorrel.")
            self.assertEqual(self.asked_for(kernel), "Your name is Sorrel.")
            self.later(kernel)
            self.assertEqual(self.asked_for(kernel), "Your name is Sorrel.")

    def test_a_name_told_in_a_turn_sage_had_no_words_for_is_still_known(self):
        state = policy.submit(Companion(), "reachy", "r1", "My name is Maya.", {}, False, addressed=True, speaker="owner")[0]
        state = policy.report_turn(state, "reachy", "r1", None, "interrupted", "", None, {})[0]
        self.assertEqual(policy._name_of(state, "owner"), "Maya")

    def test_a_guest_is_told_only_the_name_they_gave_and_the_owner_never_one_a_strange_voice_gave(self):
        kernel = self.kernel()
        self.say(kernel, "My name is Ada.", speaker="unknown")
        self.later(kernel)
        self.assertIn("don't know your name", self.asked_for(kernel, speaker="owner"))
        self.assertEqual(self.asked_for(kernel, speaker="unknown"), "Your name is Ada.")  # no voiceprint: nobody is placed
        self.say(kernel, "My name is Wren.")
        self.assertEqual(self.asked_for(kernel, speaker="guest"), policy._LINES["remembers_guest"])
        self.say(kernel, "My name is Tomas.", speaker="guest")
        self.assertEqual(self.asked_for(kernel, speaker="guest"), "Your name is Tomas.")
        self.assertEqual(self.asked_for(kernel), "Your name is Wren.")

    def test_what_they_like_is_never_made_up(self):
        """0.5.0, told only a name, answered "You love sunny mornings and good coffee", 8 of 8 times (2026-12-21)."""
        none, ask = policy._LINES.get("likes_none"), "What do I like?"
        for line in (ask, "Hey Sage, what do I like?", "So what do I enjoy?", "What do I love most?", "Do you know what I like?",
                     "What kind of things do I like?", "What do I like to do?", "What do I hate?"):
            with self.subTest(line=line):
                (self.dir / "kernel.sqlite3").unlink(missing_ok=True)
                kernel = self.kernel()
                self.say(kernel, "My name is Ines.")
                self.later(kernel)
                self.assertEqual(self.asked_for(kernel, line), none)
        self.say(kernel, "I really love plums.")
        before = len(self.asked)
        self.say(kernel, ask)
        self.assertEqual(len(self.asked), before + 1)  # said just now: the model has it in the conversation
        self.later(kernel)
        self.say(kernel, "The kettle boiled over.")
        self.later(kernel)
        self.assertEqual(self.asked_for(kernel, ask), 'You said: "I really love plums."')
        self.assertEqual(self.asked_for(kernel, ask, speaker="guest"), policy._LINES["remembers_guest"])
        for line in ("What do I like about plums?", "What would I like for dinner?", "What do I do now?", "What do you like?"):
            with self.subTest(line=line):
                before = len(self.asked)
                self.say(kernel, line)
                self.assertEqual(len(self.asked), before + 1)  # the model's to answer

    def test_a_name_however_it_was_told_never_leaves_in_a_web_search(self):
        """By bare answer or correction the line alone does not say it is a name; nor is it a record before the
        conversation is over."""
        for told in (("Do you know my name?", "Maya."), ("Do you know my name?", "maya"), ("My name is Soren.", "No, it is maya."),
                     ("My name is Soren.", "No, it is Maya."), ("My name is Maya.",), ("my name is maya",), ("Hello Sage.", "I'm Maya."),
                     ("Do you know my name?", "maya lindqvist")):
            for closed in (False, True):
                with self.subTest(told=told, closed=closed):
                    (self.dir / "kernel.sqlite3").unlink(missing_ok=True)
                    asked = []
                    kernel = self.kernel(search=lambda query, asked=asked: asked.append(query.lower()) or [])
                    for line in told:
                        self.say(kernel, line)
                    if closed:
                        self.later(kernel)
                    self.say(kernel, "Who is Maya?")
                    self.say(kernel, "What's the weather for maya's run in Oslo today?")
                    self.say(kernel, "What's the weather for Lindqvist in Oslo today?")
                    self.assertFalse([query for query in asked if "maya" in query], asked)
                    self.assertTrue(any("oslo" in query for query in asked))
                    if told[-1] == "maya lindqvist":
                        self.assertFalse([query for query in asked if "lindqvist" in query], asked)

    def test_a_name_stays_home_however_long_ago_however_often_and_in_the_very_line_searched(self):
        cases = (("Do you know my name?", "Maya.", *(f"The kettle boiled {n} times today." for n in range(12))),  # long out of the window
                 ("Do you know my name?", "maya", "LATER", "maya"),  # said again, with nothing before it
                 ("My name is Maya, can you hear me?", "LATER"),  # a question: no line is kept
                 ())
        for told in cases:
            with self.subTest(told=told):
                (self.dir / "kernel.sqlite3").unlink(missing_ok=True)
                asked = []
                kernel = self.kernel(search=lambda query, asked=asked: asked.append(query.lower()) or [])
                for line in told:
                    self.later(kernel) if line == "LATER" else self.say(kernel, line)
                self.later(kernel)
                kernel = self.kernel(search=lambda query, asked=asked: asked.append(query.lower()) or [])  # and a restart
                self.say(kernel, "I'm called Maya, who won the match today?" if not told else "Who is Maya?")
                self.say(kernel, "What's the weather for maya's run in Oslo today?")
                self.assertFalse([query for query in asked if "maya" in query], asked)
                self.assertTrue(any("oslo" in query for query in asked))

    def test_with_memory_off_a_name_stays_home_only_while_its_conversation_lasts(self):
        asked = []
        kernel = self.kernel(remembers=False, search=lambda query: asked.append(query.lower()) or [])
        self.say(kernel, "Maya, that's my name.")
        self.say(kernel, "My name is Maya.")
        self.say(kernel, "Who is Maya?")
        self.later(kernel)
        self.assertEqual(kernel.state.hushed, ())
        self.say(kernel, "Who is Maya?")
        self.assertEqual(len(asked), 1)

    def test_a_guest_s_name_never_leaves_either_and_a_singer_asked_about_may_be_looked_up_again(self):
        asked = []
        kernel = self.kernel(search=lambda query: asked.append(query.lower()) or [])
        self.say(kernel, "My name is Tomas.", speaker="guest")
        self.say(kernel, "Who is Tomas?")
        self.say(kernel, "Who is Mira Vale?")
        self.say(kernel, "What's the latest from Mira Vale?")
        self.assertEqual(len(asked), 2)
        self.assertFalse([query for query in asked if "tomas" in query])

    def test_a_forgotten_name_is_gone(self):
        kernel = self.kernel()
        self.say(kernel, "My name is Wren.")
        self.later(kernel)
        self.assertIn("forgot 1", self.say(kernel, "Forget my name."))
        self.assertIn("don't know your name", self.asked_for(kernel))
        self.later(kernel)
        kernel = self.kernel()  # nor does it come back from the journal after a restart
        self.later(kernel)
        self.assertEqual(kernel.state.facts, ())
        self.assertIn("don't know your name", self.asked_for(kernel))

    def test_the_owner_s_own_record_of_a_name_and_an_earlier_kernel_s_are_names_too(self):
        for text in ("Their name is Wren.", "My name is Wren."):
            self.assertEqual(policy._name_of(Companion(facts=(record(1, text),)), "owner"), "Wren")


class OverheardIsNotTheirs(Home):
    def test_what_the_tv_said_is_told_as_overheard_and_never_as_a_line_of_theirs(self):
        """After a match on the TV Sage told its owner they like "games and the Packers" (2026-12-20): the lines it
        overheard stood in the conversation as if the person had said them."""
        kernel = self.kernel()
        self.say(kernel, "I love the games and I love the Packers!", addressed=False, speaker="unknown")
        self.assertEqual(self.say(kernel, "What do I like?"), policy._LINES["likes_none"])  # they never said it
        self.say(kernel, "Did you hear the TV?")
        self.assertTrue(all("Packers" not in m["content"] for m in self.asked[-1].context if m["role"] != "tool"))
        self.assertIn('(overheard, not said to you) someone said "I love the games', self.told())
        self.later(kernel)
        self.assertNotIn("Packers", json.dumps(kernel.state.facts))


class ReadBack(unittest.TestCase):
    def asked(self, *facts, speaker="owner"):
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What do you remember about me?", {}, False,
                              addressed=True, speaker=speaker)[0]
        return policy.remembering(state, "reachy", 1)[2]

    def test_it_speaks_to_you_and_says_whose_words_they_are(self):
        tea = quoted(1, "I like oolong tea", at=9.0)
        self.assertEqual(self.asked(tea, quoted(2, "I keep bees.")), 'You said: "I like oolong tea." "I keep bees."')
        self.assertEqual(self.asked(record(1, "Likes oolong tea.")), 'I noted: "Likes oolong tea."')
        ada = quoted(2, "I keep bees.", who="unknown")
        self.assertEqual(self.asked(tea, ada), 'You said: "I like oolong tea." Someone said: "I keep bees."')
        self.assertEqual(self.asked(ada, speaker="unknown"), 'You said: "I keep bees."')  # no voiceprint: nobody is placed
        self.assertTrue(self.asked(quoted(1, "My name is Maya.", name="Maya")).startswith("Your name is Maya. "))

    def test_a_longest_record_can_still_be_read_back(self):
        facts = [quoted(n, ("word " * 60)[:-1] + ".", who="unknown", at=float(n)) for n in range(1, 200)]
        said = self.asked(*facts)
        self.assertIn("word word", said)
        self.assertTrue(said.endswith("And 198 more."), said)
        self.assertLessEqual(len(said), manifest.MAX_REPLY)


class OlderRecords(unittest.TestCase):
    def test_records_in_the_old_wording_stay_as_they_are_beside_quotes(self):
        old = record(1, "Their sister visits on Friday.", kind="thread", source=3)
        state = policy.decode(json.loads(json.dumps(policy.encode(Companion(facts=(old, quoted(2, "I like oolong tea.")))))))
        self.assertEqual(state.facts, (old, quoted(2, "I like oolong tea.")))
        self.assertIn("- Still open, to ask after: Their sister visits on Friday.", policy.recall(state.facts))

    def test_a_record_the_owner_rewrites_is_no_longer_a_quote(self):
        state, _ = policy.amend(Companion(facts=(quoted(1, "I like oolong tea."),)), "edit", 2.0, 1, "Likes green tea.")
        self.assertIn("\n- Likes green tea.", policy.recall(state.facts))


class Recall(unittest.TestCase):
    def test_the_block_never_passes_its_budget_however_much_is_remembered(self):
        facts = tuple(record(n, f"Fact number {n} " + "about the allotment " * 5, kind=("person", "like", "thread")[n % 3],
                             who=("owner", "unknown")[n % 2], at=float(n)) for n in range(1, 60))
        block = policy.recall(facts)
        self.assertLessEqual(len(block), policy.RECALL_CHARS)
        self.assertGreater(block.count("\n- "), 1)

    def test_with_nothing_remembered_the_block_says_so(self):
        self.assertEqual(policy.recall(()), f"{policy.MEMORY}\n{policy.NO_NAME}\n{policy.NOTHING_YET}")

    def test_the_records_that_match_and_are_not_in_the_block_ride_on_the_newest_line(self):
        few = tuple(record(n, f"Keeps bees in hive {n}.", kind="like", at=float(n)) for n in range(1, 21))
        many = few + tuple(record(20 + n, text, kind="like", at=0.0) for n, text in enumerate(
            ("Grows tomatoes on the balcony.", "Their tomatoes won a prize.", "Tomatoes are their favourite.",
             "Plays the cello.")))

        def newest(facts):
            state = policy.submit(Companion(facts=facts), "reachy", "r1", "How are my tomatoes doing?", {}, False)[0]
            return policy.compile_prompt(state, "reachy", BODY).context[-1]["content"]
        self.assertEqual(newest(few[:4] + (record(5, "Their tomatoes won a prize.", kind="like", at=0.0),)).count("omatoes"), 1)
        self.assertEqual(newest(many).count("omatoes"), 1 + policy.RECALL_EXTRA)  # the line's own, and the best
        self.assertNotIn("cello", newest(many))

    def test_a_name_from_a_fact_never_leaves_in_a_web_query(self):
        self.assertEqual(policy.needs_search("Who is Mika?", SURE, ("Their name is Mika.",)), "")

    def test_a_record_the_block_has_no_room_for_rides_on_a_line_that_asks_for_it_however_few_there_are(self):
        facts = (record(1, "Plays the cello.", kind="like", at=1.0),) + tuple(
            record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 40))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "Where is my cello?", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        self.assertNotIn("cello", prompt.system)  # the newer ones fill the block
        self.assertIn("- Plays the cello.", prompt.context[-1]["content"])

    def test_the_name_is_in_the_greeting_s_block_however_many_newer_things_are_known(self):
        name = record(1, "Their name is Wren.", at=1.0)
        likes = tuple(record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(2, 9))
        people = tuple(record(n, f"Works at bakery number {n}.", at=float(n)) for n in range(2, 9))
        for facts in ((name, *likes), (name, *people), (*people, {**name, "id": 9, "at": 0.0})):
            greeting = policy.start_proactive(Companion(facts=facts), "reachy", "k1", "greet")[0]
            self.assertIn("- Their name is Wren.", policy.compile_prompt(greeting, "reachy", BODY).system)

    def test_a_record_from_a_voice_it_could_not_place_rides_under_the_never_greet_note(self):
        facts = tuple(record(n, f"Likes honey from hive {n}.", kind="like", at=float(n)) for n in range(1, 40)) + (
            record(40, "Plays the cello.", who="unknown", at=7.0),)
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "Where is my cello, and how is hive 1?", {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", BODY)
        self.assertNotIn("cello", prompt.system)  # the owner's fill the block
        newest = prompt.context[-1]["content"]
        self.assertIn("\n- Likes honey from hive 1.\n", newest)
        self.assertIn(policy.UNPLACED + "\n- Plays the cello.", newest)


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
        self.assertEqual(policy.ago(early.timestamp(), early.replace(hour=4)), "today")  # the night is not over
        self.assertEqual(policy.ago(early.timestamp(), early.replace(hour=23, minute=59)), "last night")
        self.assertEqual(policy.ago(early.replace(hour=9).timestamp(), early.replace(hour=23)), "today")
        auckland = ZoneInfo("Pacific/Auckland")  # 13 hours ahead: there both moments are on March 9
        self.assertEqual(policy.ago(late.timestamp(), early.astimezone(auckland)), "today")
        spring = ZoneInfo("America/New_York")  # the clocks go forward on March 14: that day has 23 hours
        self.assertEqual(policy.ago(datetime(2027, 3, 13, 23, 30, tzinfo=spring).timestamp(),
                                    datetime(2027, 3, 15, 0, 15, tzinfo=spring)), "2 days ago")

    def test_each_record_in_the_block_and_on_the_line_says_when_it_was_said(self):
        at = self.at
        facts = (record(1, "Their name is Wren.", at=at(70)), record(2, "They went to the dentist.", at=at(1)),
                 record(3, "Their sister visits on Friday.", kind="thread", at=at(2)),
                 record(4, "They talked about the allotment.", kind="day", at=at(0)),
                 record(5, "Their name was Robin once.", at=0.0))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "When did I go to the dentist?", {}, False)[0]
        block = policy.compile_prompt(state, "reachy", BODY, self.NOON).system
        for line in ("- Their name is Wren. (said 2 months ago)", "- They went to the dentist. (said yesterday)",
                     "Their sister visits on Friday. (said 2 days ago)", "They talked about the allotment. (said today)",
                     "- Their name was Robin once.\n"):
            self.assertIn(line, block + "\n")
        self.assertNotIn("(said", policy.compile_prompt(state, "reachy", BODY).system)  # no clock, no guess

    def test_records_that_ride_on_the_line_are_newest_first_each_with_its_day(self):
        at = self.at
        full = tuple(record(n, f"Keeps bees in hive {n}.", kind="like", at=at(0)) for n in range(1, 21))
        facts = full + (record(30, "They had porridge for breakfast.", kind="like", at=at(2)),
                        record(31, "They had pancakes for breakfast.", kind="like", at=at(1)),
                        record(32, "They had toast for breakfast.", kind="like", at=at(3)),
                        record(33, "They had muesli for breakfast.", kind="like", at=at(4)))
        state = policy.submit(Companion(facts=facts), "reachy", "r1", "What did I have for breakfast yesterday?", {}, False)[0]
        line = policy.compile_prompt(state, "reachy", BODY, self.NOON).context[-1]["content"]
        self.assertIn(policy.RECALLED + "\n- They had pancakes for breakfast. (said yesterday)"
                      "\n- They had porridge for breakfast. (said 2 days ago)", line)
        self.assertNotIn("muesli", line)  # three at most, the newest of those that match equally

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
        line = policy.compile_prompt(state, "reachy", BODY, self.NOON).context[-1]["content"]
        self.assertIn("Thing 8 is still open", line)  # and what went still rides on a line that asks for it
        self.assertIn("(said a week ago)", line)

    def test_a_record_is_dated_by_when_it_was_said_not_by_when_it_was_kept(self):
        self.clock.now = self.NOON.timestamp() - 86400 - 7200  # Monday, 10:00
        kernel = self.kernel(tz=UTC)
        self.say(kernel, "I went to the dentist this morning.")
        said_at = self.clock.now
        self.later(kernel, 86400 + 7200)  # the kernel slept for a day
        self.assertEqual([r["at"] for r in kernel.state.facts], [said_at])
        self.say(kernel, "Good morning.")
        self.assertIn('- They said yesterday: "I went to the dentist this morning."', self.block())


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
        kernel.tick()  # nothing is remembered mid-conversation
        self.say(kernel, "What is my cat called?")
        self.assertIn("Pumpernickel", self.asked[-1].context[-1]["content"])
        self.later(kernel)
        self.assertEqual(len(self.asked), 2 + len(self.FILLER))  # one call a line, and none to remember them

    def test_at_most_two_lines_ride_and_the_newest_forty_are_kept(self):
        kernel = self.kernel()
        self.chat(kernel, "I grow tomatoes on the balcony.", "My tomatoes won a prize.", "Tomatoes need a lot of sun.")
        line, _ = self.newest(kernel, "How are my tomatoes doing?")
        self.assertEqual(line.count("omatoes"), 1 + policy.EARLIER_SHOWN)
        state = policy.Companion(earlier=tuple(f"Line {n}." for n in range(policy.SESSION_TURNS)))
        gone = (replace(policy.Exchange("One more.", "Yes."), who="owner"),)
        self.assertEqual(policy._aside(state.earlier, gone)[-1], "One more.")
        self.assertEqual(len(policy._aside(state.earlier, gone)), policy.SESSION_TURNS)

    def test_only_a_line_that_may_be_remembered_is_kept_and_a_guest_is_shown_none(self):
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
        self.assertEqual(kernel.state.earlier, ())  # memory has them now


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
        self.assertTrue(self.say(kernel, "Forget that."))
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        self.assertEqual(self.texts(kernel), ["I like oolong tea."])
        self.say(kernel, "Forget about the tea.")
        kernel = self.kernel()  # the journal still holds both lines, and is read from there on only
        self.later(kernel)
        self.assertEqual(kernel.state.facts, ())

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

    def test_weeks_on_an_earlier_kernel_s_thread_is_not_offered_and_is_there_for_the_asking(self):
        kernel = self.kernel()
        thread = record(1, "Their sister visits on Friday.", kind="thread", at=self.clock())
        with kernel.lock:
            kernel._commit(replace(kernel.state, facts=(thread, record(2, "Their name is Wren.", at=self.clock()))),
                           (policy.Row("remember", "kernel", None, thread),))
        self.say(kernel, "Hello Sage.")
        self.assertIn("Friday", self.block())
        self.later(kernel, 21 * 86400.0)
        self.say(kernel, "Hello Sage.")
        self.assertNotIn("Friday", self.told())
        self.assertIn("Wren", self.block())
        self.say(kernel, "When did my sister visit?")
        self.assertIn("Friday", self.told())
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
        self.assertEqual(len(self.asked), 4)  # and for a name, the kernel's own words
        self.say(kernel, "Tell me about the pills, please.")  # the owner again, in the same conversation
        self.assertIn("Wren", self.asked[-1].system)
        self.assertIn("- Takes their pills at nine.", self.asked[-1].system)

    def test_a_body_that_cannot_tell_voices_apart_still_gives_its_person_their_memory(self):
        kernel = self.remembered("Their name is Wren.")
        self.assertIn("Wren", self.say(kernel, "What's my name?", speaker="unknown"))  # no voiceprint enrolled: every voice is unknown
        self.assertIn("Wren", self.say(kernel, "What do you remember about me?", speaker="unknown"))
        self.say(kernel, "Hello.", speaker="unknown")
        self.assertIn("Wren", self.block())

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
        self.say(kernel, "I like oolong tea.")
        self.later(kernel)
        code, out = self.run_memory("list")
        self.assertEqual(code, 0)
        self.assertRegex(out, r'1\s+owner\s+said\s+\S+\s+I like oolong tea\.\s+<- line \d+: "I like oolong tea\."')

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
            kernel._commit(replace(kernel.state, facts=(unplaced,)), (policy.Row("remember", "kernel", None, unplaced),))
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


class OfflineScore(Home):
    """evals/memory.py: counts on a journal, never a heard line."""

    def test_sessions_counts_conversations_under_the_kernel_s_rule_and_the_share_kept(self):
        from evals import memory as scored
        kernel = self.kernel()
        for n in range(3):
            self.say(kernel, f"Line {n} of the first talk.")
            self.clock.now += 10
        self.say(kernel, "And now the weather.", addressed=False, speaker="unknown")
        self.clock.now += 400
        self.say(kernel, "I am Tomas, their neighbour.", speaker="guest")
        self.clock.now += 400
        self.say(kernel, "The evening news.", addressed=False, speaker="unknown")
        got = scored.sessions(scored.heard(kernel.journal.path))
        self.assertEqual((got["heard_lines"], got["said_to_sage"], got["kept_lines"]), (6, 4, 3))
        self.assertEqual(got["rule"], {"conversations": 2, "median": 3, "p90": 3, "longest": 3, "closed_at_cap": 0, "one_line": 1})
        self.assertEqual(got["pauses_over_all_lines"]["conversations"], 3)
        self.assertEqual(scored.conversations(range(100), 300, 40), [40, 40, 20])
        self.assertNotIn("Tomas", json.dumps(got))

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
