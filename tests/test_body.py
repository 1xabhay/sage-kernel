"""A part the body has is never denied: the kernel keeps the body's own sentence for it (preregistered §41)."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from sage import manifest, policy
from sage.journal import Journal
from sage.kernel import Kernel

CAMERA = "I have a camera. It finds and follows faces, but I can't see pictures through it."
ANTENNAS = "I have two antennas, and I can move them."
PARTS = [{"name": "camera", "words": ["camera", "cameras"], "say": CAMERA},
         {"name": "head", "words": ["head"], "say": "I have a head. I can turn it and tilt it."},
         {"name": "antennas", "words": ["antenna", "antennas"], "say": ANTENNAS}]
BODY = {"senses": ["speech"], "tools": [], "parts": PARTS}
BARE = {"senses": ["speech"], "tools": []}

ASKED = ("Do you have a camera?", "Do you have a camera in you?", "Have you got a camera?", "Sage, do you have cameras?",
         "So do you have a camera or not?", "You have a camera, right?", "You don't have a camera, do you?",
         "Does your body have a camera?", "Is there a camera in you?", "Hey, do you even have a camera?",
         "Um, do you have a camera or not?", "Do you have a camera built in?")
# An order, or talk with a part word in it: the model's, as before.
OTHER = ("I need new cameras for my car.", "My camera broke on holiday.", "Do you have a camera you'd recommend?",
         "The camera crew at the conference was dull.", "Turn off the camera on my laptop.", "Turn off your cameras.",
         "Ants use their antennas to smell.", "Do you think I should buy a camera?", "Do you have a camera bag?",
         "Do they have a camera?", "Does your sister have a camera?", "Wiggle your antennas.", "I have a camera.",
         "Do you have a camera and a tripod I could borrow?", "Did you have a camera as a kid?", "Is there a camera in the hall?")
# What Sage said on Reachy, which has a camera (journal), and the same in other words.
DENIALS = ("Cameras? I don\u2019t have any to turn off.", "I don't have cameras.",
           "No, I don\u2019t have a camera. Just my little sensors and a heart for listening!",
           "I have no camera.", "I do not have a camera to turn off.", "Sorry, I haven't got a camera.",
           "There's no camera in me.", "I'm afraid I don't have any cameras.",
           "I don't actually have a camera, so I can't see you.", "I really have no camera.", "I just don't have a camera.",
           "I don't have a physical camera.")
HONEST = (CAMERA, ANTENNAS, "I have a camera, but I can't see through it.", "I don't have a camera bag.",
          "I don't have a favourite camera.", "You don't have a camera?", "I don't have any plans.",
          "I don't have an answer about cameras.", "Cameras are fun. I don't have any news today.",
          "I don't have a view of your room.", "They don't have a camera.",
          # From a blind tester's lines (2026-12-28): idioms, and a denial denied.
          "I don't have a head for numbers, but let's try it together.", "I have no head for heights.",
          "It's not that I don't have a camera, it's that I can't see pictures through it.")


class Declared(unittest.TestCase):
    def test_a_manifest_may_list_its_parts(self):
        self.assertEqual(manifest.check_manifest(BODY)["parts"], tuple(PARTS))
        self.assertNotIn("parts", manifest.check_manifest(BARE))

    def test_a_malformed_list_is_refused(self):
        part = PARTS[0]
        for bad in ({}, "camera", ["camera"], [{**part, "name": "Camera!"}], [part, part], [{**part, "words": []}],
                    [{**part, "words": [""]}], [{**part, "words": ["a.*"]}], [{**part, "say": ""}],
                    [{**part, "say": "x" * 161}], [{**part, "say": 5}], [{**part, "extra": 1}], [{"name": "camera"}],
                    [{**part, "name": f"p{n}"} for n in range(65)]):
            with self.subTest(bad), self.assertRaises(ValueError):
                manifest.check_manifest({**BARE, "parts": bad})

    def test_the_model_is_told_nothing_new(self):
        self.assertEqual(manifest.describe("body", manifest.check_manifest(BODY)),
                         manifest.describe("body", manifest.check_manifest(BARE)))


class Reads(unittest.TestCase):
    def test_asked_whether_it_has_a_part_the_body_s_own_sentence_answers(self):
        for line in ASKED:
            with self.subTest(line):
                self.assertEqual(policy.part_answer(line, PARTS), CAMERA)
                self.assertEqual(policy.part_answer(line, ()), "")

    def test_an_order_and_ordinary_talk_are_not_answered(self):
        for line in OTHER:
            with self.subTest(line):
                self.assertEqual(policy.part_answer(line, PARTS), "")

    def test_a_denial_becomes_the_body_s_own_sentence_and_other_replies_stay(self):
        for said in DENIALS:
            with self.subTest(said):
                self.assertIn(CAMERA, policy.owns_up(said, PARTS))
                self.assertFalse(policy.denied(policy.owns_up(said, PARTS), PARTS))
                self.assertEqual(policy.owns_up(said, ()), said)
        for said in HONEST:
            with self.subTest(said):
                self.assertEqual(policy.owns_up(said, PARTS), said)


class EndToEnd(unittest.TestCase):
    def said(self, line, reply, body=BODY, step=3):
        """Everything the body was sent to say, streamed pieces and reply, from a model that writes `reply` `step`
        letters at a time; and how often the model was asked."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        asked, streamed = [], []

        def decide(prompt, heard):
            asked.append(prompt)
            output = json.dumps({"reply": reply}, ensure_ascii=False)
            for at in range(0, len(output), step):
                heard(output[at:at + step])
                streamed.append(kernel.written.get("body", ""))
            return output
        kernel = Kernel(Journal(Path(directory.name) / "k.sqlite3"), decide)
        kernel.hello("body", {"protocols": [1], "manifest": body})
        kernel.event("body", {"kind": "submitted", "turn_id": "t1", "text": line})
        deadline = time.monotonic() + 5
        while kernel.state.turn.status == "active" and time.monotonic() < deadline:
            time.sleep(0.01)
        replies = [e["text"] for e in kernel.effects("body", 0, 0, 0)["effects"] if e["kind"] == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertTrue(replies[0].startswith(streamed[-1] if streamed else ""))  # nothing heard is unsaid
        return replies[0], streamed, len(asked)

    def test_a_listed_camera_is_never_denied(self):
        for denial, step in ((denial, step) for denial in DENIALS for step in (1, 3)):  # a piece may end inside a word
            with self.subTest(denial, step=step):
                reply, streamed, _ = self.said("to kill the cameras.", denial, step=step)
                self.assertIn(CAMERA, reply)
                for piece in (*streamed, reply):
                    self.assertNotRegex(piece.replace("\u2019", "'"), r"(?i)don't|do not|have no|haven't|there's no")

    def test_asked_the_kernel_answers_and_never_asks_the_model(self):
        self.assertEqual(self.said("Do you have a camera in you?", "No."), (CAMERA, [], 0))

    def test_a_body_that_lists_no_parts_is_as_before(self):
        self.assertEqual(self.said("Let's get your cameras.", "I don't have cameras.", BARE)[0], "I don't have cameras.")

    def test_other_words_still_stream_as_they_come(self):
        _, streamed, _ = self.said("Tell me a story.", "I like the sea. I do like the wind on it too.")
        self.assertIn("I like the", " | ".join(streamed))


if __name__ == "__main__":
    unittest.main()
