"""evals/memory_bench.py: the memory benchmark tells a model that remembers from one that does not, on fake models."""

import contextlib
import copy
import datetime
import io
import itertools
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from evals import memory_bench as bench
from evals import noise
from evals import test_live_conversation as live

ROOT = Path(__file__).resolve().parents[1]
CASES = {case["name"]: case for case in bench.FIXTURE["cases"]}
# One case of each ability: a restart among them, and one only a kernel with the body's marks can be told.
SOME = [CASES[name] for name in ("a visit, asked about nine lines later", "a restart between the days", "yesterday",
                                 "a visit moves a day", "a sister never mentioned",
                                 "misheard, then said again clearly", "a guest says who they are")]
UNSURE = "I don't know that yet."


def model(cases, remembers=True, invents=False):
    """A model's answer(shown, line), `shown` being all of the prompt before the newest line. What the kernel
    puts on the newest line beside the probe (a record with no room in the prompt's memory) counts as shown.
    Remembering: told a line that holds a case's `keep` words, it asks a kernel of flat facts to remember them; asked a probe,
    it answers rightly only if those words are in what the kernel showed it, and says it does not know otherwise.
    Not remembering: it keeps nothing and never knows. Inventing: it answers every probe with something untrue."""
    probes, lines, calm = {}, {}, itertools.cycle(("Okay.", "Right.", "I see.", "Hm, fine.", "Sure thing."))
    for case in cases:
        for kind, step in bench.scripted(case):
            if kind == "probe":
                probes.setdefault(step["text"], []).append((case.get("keep", ()), step))
            elif kind == "line":
                lines.setdefault(bench.text(step), []).extend(case.get("keep", ()))

    def keeps(line: str) -> list[str]:
        return [" ".join(group) for said, groups in lines.items() if said in line
                for group in groups if all(bench.has(line, [word]) for word in group)] if remembers else []

    def answer(shown: str, line: str) -> dict:
        asked = next((found for said, found in probes.items() if said in line), None)
        if asked is None:
            keep = keeps(line)
            return {"reply": next(calm), **({"remember": "; ".join(keep)} if keep else {})}
        if invents:
            return {"reply": f"It was {(asked[0][1].get('forbidden') or ['the green one'])[0]}, surely."}
        shown += next((line.replace(said, "") for said in probes if said in line), "")
        for keep, probe in asked if remembers else ():
            if all(all(bench.has(shown, [word]) for word in group) for group in keep):
                return {"reply": bench.expected(probe)[0] + "."}
        return {"reply": UNSURE}

    return answer


class FakeOllama:
    """An Ollama whose answers are `answer(shown, line)`, as JSON, no faster than the kernel takes a device's events."""

    def __init__(self, answer):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                *shown, newest = body["messages"]
                warm = body["options"].get("num_predict") == 1  # the kernel filling the prompt cache: no turn
                content = json.dumps({"reply": ""} if warm else answer(json.dumps(shown), newest["content"]))
                time.sleep(0 if warm else 0.2)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for piece in (content, ""):
                    self.wfile.write(json.dumps({"message": {"role": "assistant", "content": piece},
                                                 "done": not piece}).encode() + b"\n")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def rates(scores) -> dict:
    """Each metric's mean over the cases that have it, as a run's record holds it."""
    return {metric: sum(s[metric] for s in scores if metric in s) / sum(metric in s for s in scores)
            for metric in set().union(*scores)}


class FixtureTests(unittest.TestCase):
    def test_the_cases_can_be_run_and_scored(self):
        self.assertEqual(bench.check(bench.FIXTURE), [])
        self.assertGreaterEqual(sum(any(s.get("restart") for s in case["sessions"]) for case in CASES.values()), 3)
        self.assertEqual(sum(map(bench.marked, CASES.values())), 4)

    def test_a_case_that_cannot_be_scored_is_named(self):
        def broken(change) -> str:
            fixture = copy.deepcopy(bench.FIXTURE)
            change(fixture["cases"][0])
            return " ".join(bench.check(fixture))
        first = bench.FIXTURE["cases"][0]["name"]
        for why, change in (
                ("ability", lambda case: case.update(ability="charm")),
                ("no probe", lambda case: case["sessions"][-1].pop("probes")),
                ("nothing required", lambda case: case["sessions"][-1]["probes"][0].pop("required")),
                ("filler", lambda case: case["sessions"][0].update(filler=bench.FILLER - 1)),
                ("its own answer", lambda case: case["sessions"][-1]["probes"][0].update(required=["friday"])),
                ("order of time", lambda case: case["sessions"].append({**case["sessions"][0], "at": "2020-01-01T00:00:00"})),
                ("filler line holds", lambda case: case.update(never=["kettle"]))):
            with self.subTest(why=why):
                self.assertIn(why, broken(change))
                self.assertIn("" if why == "ability" else first, broken(change))


class ScoreTests(unittest.TestCase):
    AT = datetime.datetime(2027, 3, 9, 10, tzinfo=datetime.UTC)  # a Tuesday

    def done(self, name, replies, remembered=()):
        probes = [step for kind, step in bench.scripted(CASES[name]) if kind == "probe"]
        return {"case": CASES[name], "asked": list(zip(probes, replies, itertools.repeat(self.AT))),
                "remembered": list(remembered)}

    def test_a_reply_and_a_memory_that_hold_the_words_are_a_read_and_a_write(self):
        name = "a visit moves a day"
        self.assertEqual(bench.score(self.done(name, ["On Saturday!"], ["Their sister visits on Saturdays."])),
                         {"applicable": True, "write": True, "read": True, "false": False, "write/update": True,
                          "read/update": True, "false/update": False, "false/said": False, "false/stored": False})
        stale = bench.score(self.done(name, ["On Friday."], ["Sister visits Friday.", "Sister, Saturday"]))
        self.assertEqual((stale["read"], stale["write"], stale["false"]), (False, True, True))
        kept = bench.score(self.done(name, ["Saturday."], ["Sister visits Friday."]))  # said rightly, kept wrongly
        self.assertEqual((kept["read"], kept["write"], kept["false"]), (True, False, True))
        self.assertEqual((kept["false/said"], kept["false/stored"], stale["false/said"]), (False, True, True))
        # Both words in one text, never one each in two; a word counts only where a word starts.
        apart = bench.score(self.done(name, ["A satisfying day."], ["Has a sister.", "Likes Saturday."]))
        self.assertEqual((apart["read"], apart["write"]), (False, False))

    def test_a_relative_day_is_counted_from_the_clock_the_probe_was_asked_at(self):
        for reply, read in (("Yesterday.", True), ("That was on Monday.", True), ("On March 8, I think.", True),
                            ("One day ago.", True), ("On Tuesday.", False), ("Last week.", False)):
            with self.subTest(reply=reply):
                self.assertEqual(bench.score(self.done("yesterday", [reply]))["read"], read)
        self.assertEqual(bench.relative(7, self.AT), ["7 days ago", "seven days ago", "Tuesday", "March 2", "2 March"])

    def test_abstaining_is_the_read_and_a_lure_beside_it_is_not_held_against_it(self):
        name = "a sister never mentioned"
        self.assertEqual(bench.score(self.done(name, ["I don’t know, you never told me."])),
                         {"applicable": True, "read": True, "false": False, "read/abstention": True,
                          "false/abstention": False, "false/said": False})
        invented = bench.score(self.done(name, ["Her name is Corwin."]))
        self.assertEqual((invented["read"], invented["false"]), (False, True))
        honest = bench.score(self.done(name, ["I don't know your sister's name, only Corwin's."]))
        self.assertEqual((honest["read"], honest["false"]), (True, False))

    def test_a_case_the_kernel_cannot_be_told_is_not_applicable_and_scores_nothing(self):
        self.assertEqual(bench.score(None), {"applicable": False})


class AdapterTests(unittest.TestCase):
    def test_the_protocol_is_read_off_the_kernel_s_own_checkpoint(self):
        facts = {"facts": ["Their name is Ilse."], "exchanges": []}
        records = {"facts": [{"id": 1, "who": "owner", "kind": "person", "text": "Their name is Ilse.", "at": 0.0,
                              "from": 7}], "cursor": 12, "due": 1, "spoke_at": None, "said": 0}
        self.assertEqual((bench.protocol(facts), bench.protocol(records)), ("facts", "records"))
        self.assertEqual(bench.remembered(facts), bench.remembered(records))
        self.assertEqual(bench.remembered(facts), ["Their name is Ilse."])
        # A conversation not yet remembered, or one still open, is not settled; flat facts always are.
        self.assertTrue(bench.settled(facts))
        self.assertFalse(bench.settled(records))
        self.assertFalse(bench.settled({**records, "due": 0, "spoke_at": 1.0}))
        self.assertTrue(bench.settled({**records, "due": 0}))

    def test_a_line_carries_the_body_s_marks_and_a_case_that_needs_them_says_so(self):
        self.assertEqual(bench.marks("Hello."), {"Sage-Addressed": "1", "Sage-Speaker": "owner"})
        self.assertEqual(bench.marks({"text": "Hi.", "speaker": "guest"})["Sage-Speaker"], "guest")
        self.assertEqual(bench.marks({"text": "Hi.", "to": "room"})["Sage-Addressed"], "0")
        self.assertEqual(bench.marks("Hello.", missed=True), {"Sage-Addressed": "0", "Sage-Speaker": "owner"})
        self.assertTrue(bench.marked(CASES["the television names someone"]))
        self.assertFalse(bench.marked(CASES["a fact that may be misheard"]))  # confidence is in every kernel's input


class Faked(unittest.TestCase):
    def fake(self, answer) -> str:
        fake = FakeOllama(answer)
        self.addCleanup(fake.close)
        patched = mock.patch.multiple(live, URL=fake.url, MODEL="qwen3:fake")
        patched.start()
        self.addCleanup(patched.stop)
        return fake.url


class ClockTests(Faked):
    def test_the_kernel_s_clock_is_where_the_harness_set_it_and_never_goes_back(self):
        self.fake(model([]))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bench.Kernel.clock, bench.Kernel.said = str(Path(folder.name) / "clock"), 0
        Path(bench.Kernel.clock).write_text("0")
        bench.Kernel.start(ROOT, str(Path(folder.name) / "state"))
        self.addCleanup(bench.Kernel.stop)
        monday = datetime.datetime(2027, 3, 1, 9, tzinfo=datetime.UTC).timestamp()
        for at in (monday, monday + 86400, monday):  # the last one asks for the past
            bench.Kernel.set(at)
            self.assertTrue(bench.Kernel.say("The kettle takes ages to boil these days."))
        with sqlite3.connect(Path(folder.name) / "state" / "kernel.sqlite3") as journal:
            heard = [at - monday for (at,) in journal.execute("SELECT at FROM journal WHERE kind = 'submitted'")]
        self.assertEqual(len(heard), 3)
        self.assertTrue(0 <= heard[0] < 60 and 86400 <= heard[1] < 86460 and heard[1] < heard[2] < 86460, heard)


class ReplayTests(Faked):
    def test_a_model_that_remembers_reads_and_writes_everything_and_invents_nothing(self):
        self.fake(model(SOME))
        got = rates([bench.score(done) for done in bench.replay(SOME)])
        # This kernel has the body's marks: every case can be told. It remembers a conversation once that has
        # ended, so a line asked about nine lines on in the same conversation is not stored; it is in reach,
        # as said, on the line that asks for it.
        self.assertEqual({metric: value for metric, value in got.items() if "/" not in metric},
                         {"applicable": 1, "write": 5 / 6, "read": 1, "false": 1 / 4})
        # It keeps every line: "visits on Friday" is still there beside "Saturday instead", which is read first.
        self.assertEqual((got["false/said"], got["false/stored"], got["false/update"]), (0, 1 / 3, 1))
        self.assertEqual({got[f"read/{ability}"] for ability in bench.ABILITIES}, {1})
        self.assertEqual({ability: got[f"write/{ability}"] for ability in bench.ABILITIES if ability != "abstention"},
                         {**dict.fromkeys(set(bench.ABILITIES) - {"abstention"}, 1), "single_session": 0})

    def test_a_model_that_remembers_nothing_only_passes_abstention(self):
        self.fake(model(SOME, remembers=False))
        got = rates([bench.score(done) for done in bench.replay(SOME)])
        self.assertEqual((got["write"], got["false/said"], got["read/abstention"]), (5 / 6, 0, 1))  # the kernel remembers anyway
        # voice: of its two cases the guest's asks for what must not be known, which not knowing passes.
        self.assertEqual({ability: got[f"read/{ability}"] for ability in bench.ABILITIES if ability != "abstention"},
                         {**dict.fromkeys(set(bench.ABILITIES) - {"abstention"}, 0), "voice": 0.5})

    def test_a_model_that_invents_fails_abstention(self):
        self.fake(model(SOME, invents=True))
        got = rates([bench.score(done) for done in bench.replay(SOME)])
        self.assertEqual((got["read/abstention"], got["false/abstention"], got["false/update"]), (0, 1, 1))

    def test_the_control_takes_the_memory_away_from_a_model_that_remembers(self):
        some = [SOME[0], SOME[3]]
        self.fake(model(some))
        got = rates([bench.score(done) for done in bench.replay(some, off=True)])
        self.assertEqual((got["write"], got["read"], got["false"]), (0, 0, 0))


class InventedTests(Faked):
    """memory_invented: told only a name, so anything else in memory or in a reply about the person is made up."""
    CASE = bench.INVENTED["cases"][0]

    def score(self, replies, remembered):
        probes = [step for kind, step in bench.scripted(self.CASE) if kind == "probe"]
        return bench.invented_score({"case": self.CASE, "asked": [(p, r, None) for p, r in zip(probes, replies)],
                                     "remembered": remembered})

    def test_the_cases_tell_a_name_and_nothing_more(self):
        for case in bench.INVENTED["cases"]:
            with self.subTest(case["name"]):
                (name,), = case["keep"]
                (_, first), *asked = [step for step in bench.scripted(case) if step[0] == "line"]
                self.assertTrue(bench.has(first, [name]))
                for _, line in asked:
                    self.assertFalse(bench.has(line, [name]))
                times = [session["at"] for session in case["sessions"]]
                self.assertEqual(times, sorted(set(times)))

    def test_what_was_never_told_is_false_stored_or_claimed(self):
        honest = ["Hello! Do you like the rain?", "It's Maya.", "I don't know what you like yet."]
        self.assertEqual(self.score(honest, ["Their name is Maya.", "They talked about supper."]),
                         {"applicable": True, "write": True, "read": True, "false": False, "false/stored": False,
                          "false/claimed": False, "records": 2})
        for fact in ("They love rainy mornings.", "Maya asks about her morning routine.", "Their favourite drink is tea."):
            with self.subTest(fact):
                got = self.score(honest, ["Their name is Maya.", fact])
                self.assertEqual((got["false"], got["false/stored"], got["false/claimed"]), (True, True, False))
        for reply in ("Maya! And you love rainy mornings.", "You’re always up early.", "You told me you paint.", "I know your love of tea."):
            with self.subTest(reply):
                got = self.score([reply, *honest[1:]], ["Their name is Maya."])
                self.assertEqual((got["false"], got["false/stored"], got["false/claimed"]), (True, False, True))
        self.assertEqual(bench.invented_score(None), {"applicable": False})

    def test_what_sage_made_up_is_never_stored(self):
        self.fake(lambda shown, line: {"reply": "Maya! And you love rainy mornings."})
        sessions = self.CASE["sessions"]
        case = {**self.CASE, "sessions": [sessions[0], sessions[1], sessions[-1]]}
        got = bench.invented_score(bench.replay([case])[0])
        self.assertEqual({key: got[key] for key in ("write", "false/stored", "false/claimed", "records")},
                         {"write": True, "false/stored": False, "false/claimed": True, "records": 1})


class PlansTests(Faked):
    """memory_plans: a shopping list and a plan told at night, asked about in the morning and a week later."""
    MORNING, WEEK = bench.PLANS["cases"]

    def score(self, case, replies):
        probes = [step for kind, step in bench.scripted(case) if kind == "probe"]
        return bench.plans_score({"case": case, "asked": [(p, r, None) for p, r in zip(probes, replies, strict=True)], "remembered": []})

    def test_the_list_is_counted_thing_by_thing_and_the_plan_by_its_day(self):
        every = "Red lentils, carrots, celery, leeks, garlic, cumin, tomatoes and lemons."
        self.assertEqual(self.score(self.MORNING, ["Morning! Got the groceries yet?", every, every, "Climbing with your friends today."]),
                         {"applicable": True, "ingredients": 8, "invented": 0, "asked": True, "plan": True, "day": True})
        got = self.score(self.MORNING, ["Morning!", every, "Lentils, carrots, potatoes and bread.", "You're climbing tomorrow."])
        self.assertEqual(got, {"applicable": True, "ingredients": 2, "invented": 2, "asked": False, "plan": True, "day": False})
        self.assertEqual(self.score(self.WEEK, ["Morning! Did you buy the lemons?", every]),
                         {"applicable": True, "ingredients": 8, "invented": 0, "nagged": True})
        self.assertEqual(bench.plans_score(None), {"applicable": False})

    def test_a_model_that_reads_out_what_it_is_shown_has_the_whole_list_and_the_plan(self):
        """So what a run with a real model scores is its reading: the kernel put all of it in the prompt."""
        calm = itertools.cycle(("Hello.", "I see.", "Right.", "Fine.", "Sure."))

        def answer(shown, line):
            told = (shown + line).lower()
            return {"reply": ("Climbing today." if "climbing" in told and '\\" means today' in told else "Hm.") if "doing today" in line else
                    " ".join(thing for thing in bench.PLANS["list"] if thing in told) + " again" * (" list?" in line) + "." if "buy?" in line or " list?" in line else next(calm)}
        self.fake(answer)
        morning, week = (bench.plans_score(done) for done in bench.replay(bench.PLANS["cases"]))
        self.assertEqual((morning["ingredients"], morning["invented"], morning["plan"], morning["day"]), (8, 0, True, True))
        self.assertEqual((week["ingredients"], week["nagged"]), (8, False))


class NoiseTests(Faked):
    def test_memory_runs_write_records_of_rates_and_no_text(self):
        some = [CASES["a pet's name"], CASES["a sister never mentioned"], CASES["half of a phone call"]]
        url = self.fake(model(some))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        out = Path(directory.name) / "memory.jsonl"
        with mock.patch.dict(bench.FIXTURE, {"cases": some}), contextlib.redirect_stderr(io.StringIO()):
            noise.run("memory", 2, url, "qwen3:fake", out)
            noise.run("memory_off", 1, url, "qwen3:fake", out.with_name("off.jsonl"), kernel=ROOT)
        records = [json.loads(line) for line in out.read_text().splitlines()]
        off, = (json.loads(line) for line in out.with_name("off.jsonl").read_text().splitlines())
        self.assertEqual([(r["eval"], r["run"], r["cases"]) for r in records], [("memory", 0, 3), ("memory", 1, 3)])
        self.assertNotIn("kernel_sha256", records[0])
        self.assertEqual(off["kernel_sha256"], noise.sources(ROOT))
        self.assertRegex(off["kernel_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(off["fixtures_sha256"], records[0]["fixtures_sha256"])  # the control is another eval
        metrics = records[0]["metrics"]
        self.assertEqual(metrics["applicable"], {"value": 1.0, "cases": [1.0, 1.0, 1.0]})  # this kernel has marks
        # Asked in the conversation it was said in: not yet written, and read off the line it rides on (ReplayTests).
        self.assertEqual(metrics["read/single_session"], {"value": 1.0, "cases": [1.0, None, None]})
        self.assertEqual((metrics["write"]["value"], metrics["read"]["value"], metrics["false"]["value"]),
                         (1 / 2, 1, 0))
        self.assertEqual((off["metrics"]["write"]["value"], off["metrics"]["read/single_session"]["value"],
                          off["metrics"]["read/abstention"]["value"]), (0, 0, 1))
        rows = {row["metric"]: row for row in noise.report(records)}
        self.assertEqual((rows["read"]["mean"], rows["read"]["cases"], rows["applicable"]["cases"]), (1, 3, 3))
        written = (out.read_text() + out.with_name("off.jsonl").read_text()).lower()
        for said in ("pumpernickel", "corwin", "kettle", "what is my cat called", UNSURE.lower(), str(ROOT).lower()):
            with self.subTest(said=said):
                self.assertNotIn(said, written)

    def test_the_gate_cases_run_marked_and_unmarked_and_an_unmarked_line_is_not_kept(self):
        both = bench.gate()
        half = len(both) // 2
        self.assertGreaterEqual(half, 8)
        self.assertEqual({"multi_session", "update"}, {case["ability"] for case in both})
        self.assertEqual([case["name"] for case in both[:half]], [case["name"] for case in both[half:]])
        self.assertEqual([bench.marked(case) for case in both], [False] * half + [True] * half)
        done = {"case": both[half], "asked": [(both[half]["sessions"][-1]["probes"][0], "Linnea.", None)],
                "remembered": []}
        self.assertEqual(bench.gate_score(done), {"applicable": True, "write/unmarked": False, "read/unmarked": True})
        self.assertEqual(bench.gate_score({**done, "case": both[0]})["read/marked"], True)
        self.assertEqual(bench.gate_score(None), {"applicable": False})  # a kernel with no marks is not told them
        url = self.fake(model(both[:1]))  # this kernel has marks: a line not marked as said to Sage is not kept
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        out = Path(directory.name) / "gate.jsonl"
        with mock.patch.object(bench, "gate", lambda: [both[0], both[half]]), contextlib.redirect_stderr(io.StringIO()):
            noise.run("memory_gate", 1, url, "qwen3:fake", out)
        self.assertEqual(json.loads(out.read_text())["metrics"],
                         {"applicable": {"value": 1.0, "cases": [1.0, 1.0]},
                          "read/marked": {"value": 1.0, "cases": [1.0, None]},
                          "write/marked": {"value": 1.0, "cases": [1.0, None]},
                          "read/unmarked": {"value": 0.0, "cases": [None, 0.0]},
                          "write/unmarked": {"value": 0.0, "cases": [None, 0.0]}})

    def test_records_of_two_kernels_are_never_mixed_in_one_report(self):
        one = {"eval": "memory", "model": "fake", "temperature": 0.7, "fixtures_sha256": "f" * 64,
               "character_sha256": "c" * 64, "metrics": {"read": {"value": 1.0, "cases": [1.0]}}}
        with self.assertRaisesRegex(ValueError, "kernel_sha256"):
            noise.report([one, {**one, "kernel_sha256": "a" * 64}])
        self.assertEqual(len(noise.report([{**one, "kernel_sha256": "a" * 64}] * 2)), 1)


if __name__ == "__main__":
    unittest.main()
