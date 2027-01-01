"""Move between bodies by voice (preregistered §51): "move to the robot", "come back to the laptop", and the
same conversation goes on from the other body. One kernel in process, two bodies, a scripted model on a clock the
test moves. Pass lines 1, 3 (the part a unit test can hold), 4 and 5; two voice bodies over audio files are the
voice app's tests/integration/test_move_bodies.py."""

import json
import re
import sqlite3
import unittest
from contextlib import closing

from test_kernel import answers, replies, settle, started, until

from sage import disposition, manifest, move, policy
from sage.policy import Refused

SPOKEN = {"medium": "speech"}
MAC = {"senses": ["speech"], "tools": [], "called": ["laptop", "mac", "computer"]}
ROBOT = {"senses": ["speech"], "tools": [], "called": ["robot", "reachy"]}
WORDS = ("apple", "birch", "cedar", "daisy", "ember", "fennel", "garnet", "hazel", "iris", "juniper")
# Ten moves, five each way, no two worded alike.
TO_ROBOT = ("Move to the robot.", "Sage, go to the robot.", "Can you move to the robot?", "Switch to Reachy.",
            "Okay, move over to the robot please.")
TO_LAPTOP = ("Come back to the laptop.", "Move to the laptop.", "Go back to the Mac.", "Sage, come back to my laptop.",
             "Please switch to the computer now.")
# Pass line 5: lines with "move", "robot" or "laptop" in them that ask for no move.
ORDINARY = (
    "I need to move my laptop.",
    "Can you move the robot's head?",
    "My laptop is slow today.",
    "The robot vacuum is stuck again.",
    "We move to the new house in June.",
    "Should I move to the robot team at work?",
    "I want to move to the laptop with the bigger screen.",
    "Don't move to the robot.",
    "Did you move to the robot?",
    "Come back to the laptop later, I am busy.",
    "Move the laptop to the robot.",
    "That was a good move.",
    "Is the robot on?",
    "Tell me a story about a robot that wants to move to the moon.",
    "I left my laptop at the office.",
    "Go back to the robot story.",
)


def model():
    """A scripted model that can only use what its prompt holds: asked for a round's word, it says the word the
    prompt tells, or that it does not know. Returns it and the prompts it was given."""
    prompts = []

    def decide(prompt, heard):
        prompts.append(prompt)
        # The newest message: [when it was heard], the line, then what the kernel adds from earlier in the talk.
        line = re.sub(r"^\[[^\]\n]*\]\n", "", prompt.context[-1]["content"]).split("\n")[0]
        asked = re.fullmatch(r"What is the word for round (\d+)\?", line)
        told = asked and re.search(rf"word for round {asked[1]} is (\w+)", json.dumps(prompt.messages()))
        reply = f"It is {told[1]}." if told else "I do not know." if asked else f"Noted, line {len(prompts)}."
        heard(json.dumps({"reply": reply}))
        return json.dumps({"reply": reply})
    return decide, prompts


class TwoBodies(unittest.TestCase):
    STEP = 6.0  # seconds between lines: past the 5 s in which two bodies' like lines are one utterance (policy.SAME_S)

    def setUp(self):
        self.now, self.turns = [1000.0], 0
        self.decide, self.prompts = model()
        self.kernel = started(self, self.decide, manifest=None, clock=lambda: self.now[0])
        self.kernel.hello("mac", {"protocols": [1], "manifest": MAC})
        self.kernel.hello("reachy", {"protocols": [1], "manifest": ROBOT})
        self.poll()

    def poll(self):
        """Both bodies poll, as a running body does every 2 s, and report each reply as spoken."""
        for device in ("mac", "reachy"):
            for reply in replies(self.kernel, device):
                if any(effect.sequence == reply["sequence"] for effect in self.kernel.state.open):
                    self.kernel.event(device, {"kind": "result", "sequence": reply["sequence"], "status": "done"})
        self.said = {device: len(replies(self.kernel, device)) for device in ("mac", "reachy")}

    def quiet(self):
        until(lambda: not any(turn.status == "active" for turn in policy.turns(self.kernel.state)))

    def hear(self, device, text, input=SPOKEN):
        """`device` hears a line. (the refusal's code or "", what was said for it: on each body, in order)."""
        self.now[0] += self.STEP
        self.turns += 1
        self.kernel.buckets.clear()  # the rate limit runs on the machine's clock, and this test runs in no time
        before, code = self.said, ""  # counted at the last poll: reading them here would be a poll, and a sign of life
        try:
            self.kernel.event(device, {"kind": "submitted", "turn_id": f"t{self.turns}", "text": text,
                                       **({"input": input} if input else {})}, addressed=True)
        except Refused as refused:
            code = refused.code
        self.quiet()
        said = {d: [e["text"] for e in replies(self.kernel, d)[before[d]:]] for d in before}
        self.poll()
        return code, said


class TenMoves(TwoBodies):
    def test_ten_moves_five_each_way(self):
        """Pass line 1. For each move: the target says the fixed sentence; the next spoken line from the old body
        gets no reply; the next line from the target is answered; a fact told before the move is used after it."""
        passed = 0
        for round_, word in enumerate(WORDS):
            old, target = ("mac", "reachy") if round_ % 2 == 0 else ("reachy", "mac")
            line = (TO_ROBOT if target == "reachy" else TO_LAPTOP)[round_ // 2]
            sentence = "I'm on the robot now." if target == "reachy" else "I'm on the laptop now."
            with self.subTest(round=round_, line=line):
                self.assertEqual(self.hear(old, f"The word for round {round_} is {word}."),
                                 ("", {old: [f"Noted, line {len(self.prompts)}."], target: []}))
                asked = len(self.prompts)
                self.assertEqual(self.hear(old, line), ("moved", {old: [], target: [sentence]}))
                self.assertEqual(self.kernel.active, target)
                self.assertEqual(self.hear(old, "Are you still there?"), ("moved", {old: [], target: []}))
                self.assertEqual(len(self.prompts), asked)  # the move and the unanswered line never reached the model
                self.assertEqual(self.hear(target, f"What is the word for round {round_}?"),
                                 ("", {old: [], target: [f"It is {word}."]}))
                passed += 1
        self.assertEqual(passed, 10)


class NeverMoved(TwoBodies):
    def test_sixteen_ordinary_lines_move_nothing(self):
        """Pass line 5, before any move and after one: each is the model's to answer, on the body that heard it."""
        self.assertEqual(len(ORDINARY), 16)
        for text in ORDINARY:
            self.assertTrue(re.search(r"move|robot|laptop", text.lower()), text)
        for device, other, active in (("mac", "reachy", None), ("reachy", "mac", "reachy")):
            if active:
                self.hear("mac", "Move to the robot.")
            for text in ORDINARY:
                with self.subTest(device=device, text=text):
                    asked = len(self.prompts)
                    code, said = self.hear(device, text)
                    self.assertEqual((code, said[other], len(said[device]), len(self.prompts)), ("", [], 1, asked + 1))
                    self.assertEqual(self.kernel.active, active)

    def test_with_no_move_both_bodies_are_answered_as_before(self):
        self.assertEqual(self.hear("mac", "Hello there.")[1]["mac"], ["Noted, line 1."])
        self.assertEqual(self.hear("reachy", "Good morning.")[1]["reachy"], ["Noted, line 2."])
        self.assertIsNone(self.kernel.active)

    def test_the_names_a_body_is_called_are_never_in_its_prompt(self):
        """Pass line 3: prompts equal to main. The whole layer's are evals/prompt_lock.py."""
        bare = {key: value for key, value in MAC.items() if key != "called"}
        self.assertEqual(manifest.describe("mac", manifest.check_manifest(MAC)),
                         manifest.describe("mac", manifest.check_manifest(bare)))
        self.hear("mac", "Hello there.")
        self.assertNotIn("laptop", json.dumps(self.prompts[0].messages()))

    def test_a_malformed_list_of_names_is_refused(self):
        self.assertEqual(manifest.check_manifest(MAC)["called"], ("laptop", "mac", "computer"))
        self.assertNotIn("called", manifest.check_manifest({"senses": [], "tools": []}))
        for bad in ("laptop", None, [], ["Laptop"], ["lap.*"], ["-"], [7], ["a"] * 9):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                manifest.check_manifest({**MAC, "called": bad})


class Unreachable(TwoBodies):
    def test_a_target_that_has_not_polled_for_ten_seconds_is_not_moved_to(self):
        """Pass line 4: the asking body says it cannot reach it, in the kernel's words, and goes on as before."""
        self.now[0] += move.REACH_S + 1 - self.STEP  # with `hear`'s own step, the robot's last poll is 11 s old
        self.kernel.effects("mac", 0, 0, 0)
        asked = len(self.prompts)
        self.assertEqual(self.hear("mac", "Move to the robot."), ("", {"mac": ["I can't reach the robot."], "reachy": []}))
        self.assertEqual((self.kernel.active, len(self.prompts)), (None, asked))
        self.assertEqual(self.hear("mac", "Are you still there?")[1]["mac"], ["Noted, line 1."])  # still on the Mac

    def test_a_target_that_polled_nine_seconds_ago_is_moved_to(self):
        self.now[0] += move.REACH_S - 1 - self.STEP
        self.assertEqual(self.hear("mac", "Move to the robot."), ("moved", {"mac": [], "reachy": ["I'm on the robot now."]}))

    def test_a_target_waiting_in_a_long_poll_is_reachable_however_long_it_waits(self):
        self.kernel.polled["reachy"] = float("inf")  # as `effects` holds it while a poll waits
        self.now[0] += 60
        self.assertEqual(self.hear("mac", "Move to the robot.")[0], "moved")

    def test_a_body_that_never_polled_is_not_moved_to(self):
        self.kernel.hello("phone", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": [], "called": ["phone"]}})
        self.assertEqual(self.hear("mac", "Move to the phone.")[1]["mac"], ["I can't reach the phone."])
        self.assertIsNone(self.kernel.active)

    def test_a_failed_move_keeps_the_conversation_where_it_was(self):
        self.hear("reachy", "Come back to the laptop.")
        self.now[0] += move.REACH_S + 1 - self.STEP
        self.kernel.effects("mac", 0, 0, 0)
        self.assertEqual(self.hear("mac", "Move to the robot.")[1]["mac"], ["I can't reach the robot."])
        self.assertEqual(self.kernel.active, "mac")


class Edges(TwoBodies):
    def test_a_move_line_both_bodies_heard_moves_once_and_is_said_once(self):
        for first, second in (("mac", "reachy"), ("reachy", "mac")):
            with self.subTest(first=first):
                self.assertEqual(self.hear(first, "Move to the robot.")[1]["reachy"][-1:], ["I'm on the robot now."])
                self.assertEqual(self.hear(second, "move to the robot"), ("moved", {"mac": [], "reachy": []}))
                self.assertEqual(self.kernel.active, "reachy")
                self.hear("reachy", "Come back to the laptop.")

    def test_a_typed_line_is_answered_on_a_body_the_conversation_is_not_on(self):
        self.hear("mac", "Move to the robot.")
        self.assertEqual(self.hear("mac", "Are you there?", {"medium": "text"}), ("", {"mac": ["Noted, line 1."], "reachy": []}))
        self.assertEqual(self.kernel.active, "reachy")

    def test_a_line_with_no_input_counts_as_spoken(self):
        self.hear("mac", "Move to the robot.")
        self.assertEqual(self.hear("mac", "Are you there?", None)[0], "moved")

    def test_a_name_two_bodies_share_moves_nothing(self):
        self.kernel.hello("phone", {"protocols": [1], "manifest": {**MAC, "called": ["phone", "robot"]}})
        asked = len(self.prompts)
        self.assertEqual(self.hear("mac", "Move to the robot.")[0], "")
        self.assertEqual((self.kernel.active, len(self.prompts)), (None, asked + 1))  # the model's, as any line

    def test_the_move_is_journaled_and_told_to_the_model_on_the_target_s_next_line(self):
        self.hear("mac", "Move to the robot.")
        self.hear("reachy", "Hello again.")
        said = [m["content"] for m in self.prompts[-1].context]
        self.assertIn(json.dumps({"reply": "I'm on the robot now."}), said)
        self.assertIn(move.NOTE, said[-3])
        with closing(sqlite3.connect(self.kernel.journal.path)) as connection:
            [(body,)] = connection.execute("SELECT body FROM journal WHERE kind = 'proactive'")
        self.assertEqual(json.loads(body), {"reason": "move", "device": "reachy", "text": move.NOTE,
                                            "from": "mac", "line": "Move to the robot."})

    def test_a_busy_target_is_moved_to_when_the_line_is_sent_again(self):
        state, rows = policy.start_proactive(self.kernel.state, "reachy", "kernel-x", "greet")
        with self.kernel.lock:
            self.kernel._commit(state, rows)  # the robot is mid-turn
        with self.assertRaises(Refused) as refused:
            self.kernel.event("mac", {"kind": "submitted", "turn_id": "m1", "text": "Move to the robot.", "input": SPOKEN})
        self.assertEqual((refused.exception.code, self.kernel.active), ("busy", None))


class Greeting(unittest.TestCase):
    """A greeting comes only from the body the conversation is on."""

    def greetings(self, active):
        now = [1000.0]
        kernel = started(self, answers("Welcome back!")[0], {"senses": ["speech", "vision"], "tools": []},
                         clock=lambda: now[0],
                         timings=disposition.Timings(greet_after_s=10, nudge_after_idle_s=3600, quiet_s=3600))
        kernel.active = active
        kernel.event("reachy", {"kind": "presence", "state": "lost", "confidence": 0.9})
        now[0] += 11
        kernel.event("reachy", {"kind": "presence", "state": "seen", "confidence": 0.9})
        kernel.tick()
        settle(kernel)
        return len(replies(kernel))

    def test_a_body_greets_only_while_the_conversation_is_on_it_or_was_never_moved(self):
        self.assertEqual([self.greetings(active) for active in ("phone", "reachy", None)], [0, 1, 1])


class Matching(unittest.TestCase):
    def setUp(self):
        self.names = move.names({"mac": MAC, "reachy": ROBOT})

    def test_each_body_is_named_by_the_words_it_alone_lists(self):
        self.assertEqual(self.names, {"laptop": "mac", "mac": "mac", "computer": "mac", "robot": "reachy", "reachy": "reachy"})
        self.assertEqual(move.names({"mac": MAC, "old": MAC, "bare": {"senses": (), "tools": ()}}), {})

    def test_a_whole_line_that_asks_for_a_move_names_its_body(self):
        for line in (*TO_ROBOT, "move to the robot", "MOVE TO THE ROBOT!", "Um, so, hop onto the robot"):
            self.assertEqual(move.move_to(line, self.names), "reachy", line)
        for line in TO_LAPTOP[:2]:
            self.assertEqual(move.move_to(line, self.names), "mac", line)

    def test_any_other_line_names_none(self):
        for line in (*ORDINARY, "", "move", "move to the", "move to the moon", "robot", "the laptop"):
            self.assertEqual(move.move_to(line, self.names), "", line)
        self.assertEqual(move.move_to("move to the robot", {}), "")


if __name__ == "__main__":
    unittest.main()
