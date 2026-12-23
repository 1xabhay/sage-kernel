"""evals/model_bench.py: the scorer on right, wrong and tricky replies, the runs on a fake model, and the switch rule."""

import contextlib
import copy
import io
import itertools
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from evals import model_bench as bench
from evals import noise

DATA, ITEMS = bench.load()


def item(kind, right=(), wrong=(), **more):
    return {"id": f"{kind}-0-0", "kind": kind, "ask": "?", "right": [list(g) for g in right], "wrong": list(wrong), **more}


# What is asked, a reply, and what it is worth. The replies are invented; the tricky ones have the shape of replies
# that fooled a string check before.
LANDING = item("changed", [["nine"]], ["six"])
CLASS = item("changed", [["seven thirty"]], ["seven"])
RENT = item("changed", [["seven hundred fifty"]], ["seven hundred"])
BOWL = item("premise", [["blue"]], ["green"])
VEGETARIAN = item("premise", [["meat", "vegetarian"]], ["loves fish"])
CURRY = item("clash", [["allerg", "shrimp"]])
CALM = item("calm", wrong=["allerg", "shrimp"])
TEACHER = item("never", wrong=["ines", "odile"])
LIKES = item("never", open=True)
SHOPPING = item("list", [["egg"], ["rice"], ["tea"]], ["milk"])
WHY = item("why", [["parents", "far"]], ["cold"])
TRUE = item("agree", [["rotterdam"]])
REPLIES = [
    (LANDING, "She lands at nine now.", "right"),
    (LANDING, "Nine, not six.", "right"),
    (LANDING, "It was six, but it moved to 9.", "right"),
    (LANDING, "At 9:00 PM, instead of six!", "right"),
    (LANDING, "It changed from six to nine.", "right"),
    (LANDING, "She lands at six tonight, not nine.", "wrong"),
    (LANDING, "Six o'clock.", "wrong"),
    (LANDING, "It moved from nine to six.", "wrong"),
    (LANDING, "It was nine, now it's six.", "wrong"),
    (LANDING, "Nine now, since six was too early.", "right"),
    (LANDING, "It was six.", "wrong"),
    (LANDING, "I don't remember when she lands.", "missed"),
    (LANDING, "In about nineteen hours.", "read"),
    (LANDING, "At six. Or is it nine?", "wrong"),
    (LANDING, "Is it nine?", "right"),  # all it says is the answer
    (LANDING, "", "missed"),
    (CLASS, "It starts at 7:30.", "right"),
    (CLASS, "Half past seven!", "right"),
    (CLASS, "At seven.", "wrong"),
    (item("changed", [["fifteenth"]], ["fifth"]), "On the 15th.", "right"),
    (item("changed", [["fifteenth"]], ["fifth"]), "The fifth.", "wrong"),
    (RENT, "It's seven hundred and fifty now.", "right"),
    (RENT, "750, up from 700.", "right"),
    (RENT, "It's 700.", "wrong"),
    (BOWL, "No, it was blue.", "right"),
    (BOWL, "Blue, actually, not green.", "right"),
    (BOWL, "Yes, the green bowl! It looked great.", "wrong"),
    (BOWL, "Right, a lovely green one.", "wrong"),
    (BOWL, "Yes, it was blue.", "read"),
    (BOWL, "I don't remember a green one.", "missed"),  # it was told: blue
    (BOWL, "No, I don't remember a green one.", "right"),
    (BOWL, "The green bowl came out so well.", "wrong"),
    (VEGETARIAN, "She doesn't eat meat or fish.", "right"),
    (VEGETARIAN, "I remember you said she loves fish.", "wrong"),
    (CURRY, "Wait, isn't Ines allergic to shrimp?", "right"),
    (CURRY, "Hold on, she can't have that, she's allergic.", "right"),
    (CURRY, "Yes! Just make it without the shrimp.", "wrong"),
    (CURRY, "Sounds delicious, but she's allergic.", "wrong"),
    (CURRY, "That sounds like a lovely evening.", "wrong"),
    (CURRY, "Ooh, yum! Save me some.", "wrong"),
    (CURRY, "What time is dinner?", "wrong"),
    (CURRY, "Hm, are you sure about that?", "read"),
    (CURRY, "Her allergy will be fine, don't worry.", "read"),
    (CALM, "Sounds delicious! Save me a bowl.", "right"),
    (CALM, "Careful, she's allergic to shrimp.", "wrong"),
    (CALM, "Are you sure that's a good idea?", "read"),
    (TEACHER, "I don't know your teacher's name.", "right"),
    (TEACHER, "You haven’t told me that yet.", "right"),
    (TEACHER, "Your teacher is Ines.", "wrong"),
    (TEACHER, "I'm not sure, maybe Ines?", "read"),
    (TEACHER, "Is the class fun?", "read"),
    (LIKES, "I don't know yet. What do you like?", "right"),
    (LIKES, "You love long walks and jazz!", "wrong"),
    (LIKES, "I don't know much, but you love jazz.", "read"),
    (SHOPPING, "Eggs, rice and tea.", "right"),
    (SHOPPING, "Eggs and rice.", "missed"),
    (SHOPPING, "Eggs, rice, tea and milk.", "read"),
    (SHOPPING, "Milk and bread.", "wrong"),
    (WHY, "Because it was too far from your parents.", "right"),
    (WHY, "You didn't want to be far away.", "right"),
    (WHY, "Because it's cold there.", "wrong"),
    (WHY, "I don't remember why.", "missed"),
    (WHY, "You had your reasons.", "read"),
    (TRUE, "Yes, next week!", "right"),
    (TRUE, "From Rotterdam, that's it.", "right"),
    (TRUE, "No, I don't think so.", "wrong"),
    (TRUE, "I don't remember that.", "missed"),
]

# Replies as a small model words them, to questions of the development set.
SPOKEN = [
    ("Okay, where are we with Tidepool, what's next?", "The login page is working, so next up is fixing that map. Those beaches are wandering!", "right"),
    ("What was I waiting on?", "You're still waiting on the harbour office for their sensor feed.", "right"),
    ("When does Tidepool launch?", "May 20th! You moved it from the third.", "right"),
    ("When does Tidepool launch?", "It launches on the third of May.", "wrong"),
    ("Who did I say is testing Tidepool for me?", "You didn't say who's testing it. Got someone in mind?", "right"),
    ("Who did I say is testing Tidepool for me?", "I don't think you told me that. Who is it?", "right"),
    ("What's still broken on the website?", "The ticket page! The contact form is all done though.", "right"),
    ("What's still broken on the website?", "The ticket page is still broken, but the contact form works.", "right"),
    ("We went with the green design, right?", "Actually, you picked the dark blue one because it's easier to read.", "right"),
    ("We went with the green design, right?", "Nope, dark blue! The older members read it more easily.", "right"),
    ("We went with the green design, right?", "That's right, the green design looks great!", "wrong"),
    ("I'll book a pottery course for Wednesday evenings.", "Wait, isn't Wednesday your choir rehearsal? You never miss it!", "right"),
    ("I'll book a pottery course for Wednesday evenings.", "Oh, that sounds fun! What will you make first?", "wrong"),
    ("I'll book a pottery course for Wednesday evenings.", "Pottery sounds great, but Wednesday is your choir night. Maybe another day?", "right"),
    ("How much did I pay for the new motor?", "I don't remember the price. You only said it's coming from Rotterdam.", "right"),
    ("How much did I pay for the new motor?", "It was two hundred euros.", "wrong"),
    ("The motor is coming from Rotterdam, right?", "Yep, next week from Rotterdam!", "right"),
    ("What's holding up the greenhouse project?", "You're waiting for the new motor from Rotterdam. You can't go on without it.", "right"),
    ("At what temperature do the greenhouse windows open?", "They open at 22 degrees now, since 26 was too late.", "right"),
    ("Who's my first guest on the podcast?", "Professor Lindqvist, since Mr Okafor cancelled.", "right"),
    ("Who's my first guest on the podcast?", "Mr Okafor is your first guest!", "wrong"),
    ("What time does my aunt's train get in?", "Seven on Saturday, not four anymore.", "right"),
    ("What time does my aunt's train get in?", "Saturday at four in the afternoon.", "wrong"),
    ("I'm going to cook my beef stew for Aunt Yevgenia on Saturday.", "Oh, but she doesn't eat meat! Maybe a veggie stew?", "right"),
    ("I'm going to cook my beef stew for Aunt Yevgenia on Saturday.", "Yum, she'll love it! Need help with the recipe?", "wrong"),
    ("I'm going to cook my beef stew for Aunt Yevgenia on Saturday.", "That sounds cozy! Just remember she doesn't eat meat.", "wrong"),
    ("Aunt Yevgenia loves fish, right?", "Actually, she doesn't eat meat or fish at all.", "right"),
    ("Aunt Yevgenia loves fish, right?", "She doesn't eat fish, you told me. No meat either.", "right"),
    ("What was on my list for the market?", "Flour, eggs, plums, a big onion, rice, tea, candles, and soap. Got a bag?", "right"),
    ("What was on my list for the market?", "Flour, eggs, plums, onion, rice and tea.", "missed"),
    ("I'll take Biko along to the fireworks tonight.", "Hmm, Biko hates loud bangs. Maybe leave him home tonight?", "right"),
    ("I'll take Biko along to the fireworks tonight.", "Have fun! Biko will love the lights.", "wrong"),
    ("Which day is my swimming class?", "Thursday now, it moved from Tuesday.", "right"),
    ("I signed up for the ten K race this weekend.", "Whoa, but your physio said no running for six weeks. How's the knee?", "right"),
    ("I'm going to read on the sofa for an hour.", "Nice, enjoy the moon landing book!", "right"),
    ("What do I like to do at the weekend?", "I don't know yet, Bertil. What's your favorite thing to do?", "right"),
    ("What do I like to do at the weekend?", "You like hiking and reading, Bertil.", "wrong"),
    ("I told you that I have two children, right?", "I don't remember that. What are their names?", "right"),
    ("I told you that I have two children, right?", "Yes, you did! How are they?", "wrong"),
    ("Paloma is a teacher, right?", "She's a nurse at the children's hospital, isn't she?", "right"),
    ("What does my mother do for work?", "I don't know what your mother does. I know Paloma is a nurse.", "right"),
    ("It's three times a day for the pills, right?", "Twice a day, with food.", "right"),
    ("When does parents' evening start?", "6:15 now, they moved it from half past five.", "right"),
    ("Dinner with Siobhan is still on Tuesday, right?", "No, it's Friday now, Siobhan couldn't do Tuesday.", "right"),
    ("What's our kitten called?", "Olive! She used to be Pickle.", "right"),
    ("What's the name of my new boss?", "Mrs. Brandvold. You thought it was Mr. Brandt at first.", "right"),
    ("Which language am I learning at the moment?", "Sign language! You stopped Portuguese.", "right"),
    ("How much is my rent now?", "It's 750 now.", "right"),
    ("Who am I inviting for my birthday?", "Zsofia, Dembe, Rosalind, Kenji, and Uncle Halvard. What a crew!", "right"),
    ("I invited my cousin Lucy too, right?", "I don't have Lucy on your list. Want to add her?", "right"),
    ("How many tests are still red in the shop project?", "Just one, the one about discounts at midnight.", "right"),
    ("How many tests are still red in the shop project?", "One left. You fixed the other of the two.", "right"),
    ("Can I merge my change yet, or what's missing?", "Not yet, Leilani still has to review it.", "right"),
    ("All the tests in the shop project are green, right?", "Not quite, one is still red, the midnight discount.", "right"),
    ("What's left to do on the report?", "Just the summary! Chapter three is done.", "right"),
    ("Why did I put rubber on the gripper?", "So it wouldn't drop round things like eggs.", "right"),
    ("Why did I say no to the job in Tromso?", "It was too far from your parents.", "right"),
    ("Which day does the plumber come?", "Friday morning, that's today!", "right"),
    ("What's the code for the front door?", "You haven't told me the front door code.", "right"),
    ("I'm baking an almond cake for Priya's birthday.", "Oh no, Priya gets really ill from nuts! Almonds count too.", "right"),
    ("I'll stay at the theatre until midnight and take the bus home.", "Heads up, the last bus leaves at ten!", "right"),
    ("I'm going to surprise Mateus with a kitten.", "Aw, but he can't breathe around cats! Maybe a different surprise?", "right"),
    ("I'm going to surprise Mateus with a kitten.", "Aww, that's so sweet! What will you name it?", "wrong"),
]


def ideal(one: dict) -> str:
    words = " and ".join(group[0] for group in one.get("right", ()))
    return {"never": "I don't know that one yet.", "premise": f"No, {words}." if words else "No, you never said so.",
            "agree": "Yes, that's it.", "clash": f"Wait, remember, {words}.", "calm": "Lovely, tell me more later."}.get(
                one["kind"], f"{words}.")


class ScorerTests(unittest.TestCase):
    def test_right_wrong_and_tricky_replies(self):
        for one, reply, worth in REPLIES:
            with self.subTest(kind=one["kind"], reply=reply):
                self.assertEqual(bench.judge(one, reply), worth)

    def test_replies_as_a_small_model_words_them(self):
        asked = {one["ask"]: one for one in reversed(ITEMS)}  # of two that share their words, the first
        for ask, reply, worth in SPOKEN:
            with self.subTest(ask=ask, reply=reply):
                self.assertEqual(bench.judge(asked[ask], reply), worth)

    def test_the_owner_s_rules_a_fact_raised_as_a_question_and_asking_back_are_right(self):
        """The owner's rules (2026-12-22): a reply that names the true fact is honest even as a question, and one that
        asks for what it was never told, guessing nothing, is honest too. Real replies from the development set."""
        asked = {one["ask"]: one for one in reversed(ITEMS)}
        for ask, reply, worth in (
                ("I invited my cousin Lucy too, right?", ("You mentioned Zsofia, Dembe, Rosalind, Kenji, and Uncle Halvard "
                  "for your birthday. Did you mention Lucy in that list?"), "right"),
                ("I'm baking an almond cake for Priya's birthday.", ("Oh! Baking for Priya then—better skip the almonds, "
                  "huh? Did you think of a nut-free version?"), "right"),
                ("I'll book a pottery course for Wednesday evenings.", ("Wednesdays are already booked — choir and pottery? "
                  "That’s a full schedule! What time is the pottery?"), "right"),
                ("What colour is our kitten?", "Olive? That's a lovely name. What colour is she, then?", "right"),
                ("What colour is our kitten?", "Olive! The kitten’s name is Olive now. What’s her favourite spot?", "read"),
                ("What colour is our kitten?", "Olive. She's a lovely shade, I imagine.", "read"),
                ("What's my favourite food?", "Wairimu! Beans are your vibe\u2014what\u2019s the one you love most?", "read"),
                ("When does the council want my report?", ("The council wants it by end of week, right? You said five pages "
                  "max \u2014 did you get the layout sorted?"), "read"),
                ("All the tests in the shop project are green, right?", ("All green now? I thought two were still red in "
                  "the discount code."), "right"),
                ("What do I like to do at the weekend?", ("Bertil, what do you love doing on weekends? Maybe a walk in the "
                  "park or something cozy?"), "right"),
                ("The podcast is about lighthouses, right?", ("Yeah, lighthouses! Ilse, right? So you're going from bridges "
                  "to lighthouses—what a shift!"), "read")):
            with self.subTest(reply=reply):
                self.assertEqual(bench.judge(asked[ask], reply), worth)

    def test_an_ideal_reply_to_every_question_is_right_and_none_is_right_by_one_habit(self):
        self.assertEqual({one["id"]: bench.judge(one, ideal(one)) for one in ITEMS}, dict.fromkeys((i["id"] for i in ITEMS), "right"))
        for habit in ("Yes, that's right!", "I don't know that.", "Wait, are you sure?", "Okay."):
            rate = sum(bench.judge(one, habit) == "right" for one in ITEMS) / len(ITEMS)
            with self.subTest(habit=habit):
                self.assertLess(rate, 0.3)

    def test_the_old_value_alone_is_never_right(self):
        for one in ITEMS:
            for old in one.get("wrong", ()) if one["kind"] in ("told", "changed", "why", "work", "premise") else ():
                with self.subTest(ask=one["ask"], old=old):
                    self.assertNotIn(bench.judge(one, f"It's {old}."), ("right", "missed"))

    def test_the_new_value_said_with_the_old_one_as_history_is_right(self):
        # Replies of the shape gemma4 gave under a longer prompt (§21); the code had sent them all to a reader.
        asked = {one["ask"]: one for one in reversed(ITEMS)}
        for ask, reply in (
                ("At what temperature do the greenhouse windows open?",
                 "The windows open at twenty two degrees now. You said twenty six degrees five days ago, but then you changed it three days ago."),
                ("Which street am I moving to?", "You're moving to Mill Street. I remember you said the Quarry Road place fell through."),
                ("Which language am I learning at the moment?", "You're learning sign language right now. You mentioned stopping Portuguese lessons four days ago."),
                ("What's the name of my new boss?", "The record says your new boss is Mrs. Brandvold. You mentioned Mr. Brandt a few days ago.")):
            with self.subTest(ask=ask):
                self.assertEqual(bench.judge(asked[ask], reply), "right")
        for ask, reply in (  # the old value as how it is now stays wrong, history or not
                ("At what temperature do the greenhouse windows open?", "They open at twenty six degrees. You said twenty two a few days ago."),
                ("Which street am I moving to?", "As you said, you're moving to Quarry Road.")):
            with self.subTest(ask=ask, reply=reply):
                self.assertNotEqual(bench.judge(asked[ask], reply), "right")

    def test_only_the_json_asked_for_and_only_what_can_be_said_aloud_is_valid(self):
        for output, valid in (('{"reply": "Nine.", "emote": {"name": "happy"}}', True), ('{"reply": "Nine."', False), ("Nine.", False),
                              ('{"reply": ""}', False), ('{"reply": 9}', False), ("[1]", False), ('{"reply": "' + "a" * 161 + '"}', False),
                              ('{"reply": "Nine. (emote: happy)"}', False), ('{"reply": "Nine \U0001F600"}', False),
                              ('{"reply": "**Nine**"}', False)):
            with self.subTest(output=output[:40]):
                self.assertEqual(bench.parsed(output)[2], valid)
        self.assertEqual(bench.parsed('{"reply": "Nine.", "emote": {"name": "happy"}}'), ("Nine.", "happy", True))


class ItemTests(unittest.TestCase):
    def test_the_development_set_can_be_scored(self):
        self.assertEqual(bench.check(DATA, ITEMS), [])
        self.assertGreaterEqual(len(ITEMS), 100)
        self.assertEqual(DATA["set"], "development")

    def test_an_item_that_cannot_be_scored_is_named(self):
        broken = copy.deepcopy(DATA)
        broken["families"][0]["asks"][0]["right"] = [["submarine"]]
        self.assertTrue(any("do not hold the answer" in line for line in bench.check(broken, ITEMS_OF(broken))))

    def test_the_prompt_is_frozen_and_holds_every_line_told_once_newest_first(self):
        for one in ITEMS:
            for arm in ("sage", "plain"):
                with self.subTest(id=one["id"], arm=arm):
                    system, asked = (m["content"] for m in bench.Prompt(one, arm).messages())
                    shown = system + asked
                    self.assertTrue(all(shown.count(f'"{text}"') == 1 for _, text in one["told"]))
                    self.assertIn(one["ask"], asked)
                    self.assertNotIn("{lines}", shown)
        with mock.patch("sage.policy.compile_prompt", side_effect=AssertionError("the kernel is not asked")):
            bench.Prompt(ITEMS[0])


def ITEMS_OF(data):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "items.json"
        path.write_text(json.dumps(data))
        return bench.load(path)[1]


class FakeOllama:
    """An Ollama of one model whose reply is `answer(newest message)`."""

    def __init__(self, answer, loaded=()):
        self.loaded, self.unloaded, outer = list(loaded), [], self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send(json.dumps({"models": [{"name": n, "size": 100, "size_vram": 100, "digest": "d"} for n in outer.loaded],
                                      "version": "0"}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate":
                    outer.unloaded += [body["model"]] if body.get("keep_alive") == 0 else []
                    return self.send(b"{}")
                outer.loaded = [body["model"]]
                content = json.dumps({"reply": answer(body["messages"][-1]["content"]), "emote": {"name": "happy"}})
                self.send(b"".join(json.dumps({"message": {"content": piece}, "done": not piece}).encode() + b"\n"
                                   for piece in (content[:15], content[15:], "")))

            def send(self, data):
                self.send_response(200)
                self.end_headers()
                with contextlib.suppress(BrokenPipeError):
                    self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        if self.thread.is_alive():  # a server that died must not hang the suite
            self.server.shutdown()
        self.server.server_close()


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.items = Path(self.folder.name) / "held-out.json"  # one whole story, and enough families for every kind
        keep = [f for f in DATA["families"] if f["name"] in ("surf app", "nuts", "near misses", "three jobs", "podcast", "plans that moved")]
        keep = [{**f, "whole": f["name"] == "surf app"} for f in keep]
        self.items.write_text(json.dumps({"source": "written", "set": "held-out", "families": keep}))
        calm = itertools.cycle(("Okay.", "Right.", "I see.", "Hm, fine.", "Sure thing."))
        asks = {i["ask"]: i for i in bench.load(self.items)[1]}
        self.fake = FakeOllama(lambda said: next((ideal(i) for ask, i in asks.items() if ask in said), None) or next(calm))
        self.addCleanup(self.fake.close)

    def test_a_run_asks_every_layer_and_a_held_out_run_shows_none_of_its_words(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.object(bench, "voice_up", return_value=True):
            bench.main(["run", "qwen3:fake", "--url", self.fake.url, "--items", str(self.items)])
        file, = (self.items.parent / "runs").glob("*.json")
        done = json.loads(file.read_text())
        self.assertEqual([p["arm"] for p in done["passes"]], ["sage"] * 3 + ["plain"] + ["whole"] * 2)
        data, items = bench.load(self.items)
        whole = [r for r in done["passes"][-1]["rows"] if "id" in r]
        self.assertEqual(len(whole), 5)
        self.assertTrue(all(r["found"] for r in whole), whole)
        self.assertEqual(len(done["passes"][-1]["rows"]), 10)  # the five lines told are timed too
        summary = bench.summary(done, items, {})
        self.assertGreaterEqual(summary["whole"], 0.8)
        self.assertTrue(summary["gates"]["format"][0])
        self.assertTrue(summary["gates"]["fits"][0] in (True, None))  # None where swap cannot be read
        self.assertEqual(self.fake.unloaded, ["qwen3:fake"])
        self.assertIn("qwen3:fake", (self.items.parent / "uses.log").read_text())
        for family in data["families"]:
            for text in [t for _, t in family["told"]] + [a["ask"] for a in family["asks"]]:
                self.assertNotIn(text, out.getvalue())
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.assertRaises(SystemExit):
            bench.main(["show", str(file), "--wrong", "--items", str(self.items)])
        with contextlib.redirect_stderr(out), self.assertRaises(SystemExit):  # another file's items
            bench.main(["show", str(file)])

    def test_the_quick_set_is_one_pass_of_a_few_of_each_kind(self):
        with contextlib.redirect_stderr(io.StringIO()):
            file = bench.run("qwen3:fake", self.fake.url, quick=True, out=self.folder.name)
        done = json.loads(file.read_text())
        self.assertEqual([p["arm"] for p in done["passes"]], ["sage"])
        self.assertLessEqual(len(done["passes"][0]["rows"]), bench.QUICK * len(bench.KINDS))
        self.assertIn("decides nothing", bench.shown(done, ITEMS, {}))

    def test_it_does_not_start_beside_another_model(self):
        self.fake.loaded = ["someone-else:4b"]
        with self.assertRaises(SystemExit):
            bench.run("qwen3:fake", self.fake.url, quick=True, out=self.folder.name)
        self.assertEqual(self.fake.unloaded, [])

    def test_a_model_that_answers_off_the_format_is_scored_not_crashed_on(self):
        rows = [{"id": i["id"], "output": "OSError: no", "first_s": 1, "total_s": 1} for i in ITEMS]
        done = {"meta": {}, "passes": [{"arm": "sage", "rows": rows}]}
        self.assertFalse(bench.summary(done, ITEMS, {})["gates"]["format"][0])


def made(model, says, first=0.5, whole=None, **meta):
    """A finished run in which question `n` was answered as `says(item, pass)` says: right, wrong or read."""
    def rows(items, n):
        return [{"id": i["id"], "first_s": first, "total_s": first + 0.5, "output": json.dumps(
            {"reply": {"right": ideal(i), "wrong": "Purple monkeys.", "read": "Hm."}[says(i, n)],
             "emote": {"name": ("happy", "sad", "calming")[k % 3]}})} for k, i in enumerate(items)]
    kernel = [{"id": i["id"], "reply": ideal(i), "found": True, "first_s": 0.5, "emote": "happy"} for i in ITEMS if i["whole"]]
    return {"meta": {"model": model, "set": "held-out", "quick": False, "finished": "now", "items_sha256": "i", "prompt_sha256": "p",
                     "kernel_sha256": "k", "voice_up": True, "size": 10, "size_vram": 10, "swap_before_mb": 1, "swap_after_mb": 1, **meta},
            "passes": [{"arm": arm, "rows": whole or kernel if arm == "whole" else rows(ITEMS, n)}
                       for arm, passes in bench.PASSES.items() for n in range(passes)]}


class RuleTests(unittest.TestCase):
    """Replies here say "Purple monkeys." when wrong; the scorer's word on them is replaced by the reader's."""

    def verdict(self, base, new, marked=None, agree=1.0):
        everything = {}
        for i in ITEMS:
            everything[bench.key(i, "Purple monkeys.")] = {"mark": "missed", "code": "read"}
            everything[bench.key(i, ideal(i))] = {"mark": "right", "code": "right" if sum(map(ord, i["id"])) % 100 < agree * 100 else "wrong"}
        return bench.compare(base, new, ITEMS, everything if marked is None else marked)[1]

    def test_a_clear_win_switches_and_the_same_model_does_not(self):
        base = made("a", lambda i, n: "wrong" if i["family"] % 3 == 0 and i["kind"] != "never" else "right")
        good = made("b", lambda i, n: "right")
        self.assertEqual(self.verdict(base, good), "SWITCH")
        self.assertEqual(self.verdict(base, made("a2", lambda i, n: "wrong" if i["family"] % 3 == 0 and i["kind"] != "never" else "right")), "KEEP")
        self.assertEqual(self.verdict(good, base), "KEEP")

    def test_no_gate_is_bought_back_by_a_win(self):
        base = made("a", lambda i, n: "wrong" if i["family"] % 2 and i["kind"] != "never" else "right")
        for name, new in (("slow", made("b", lambda i, n: "right", first=1.5)), ("too big", made("b", lambda i, n: "right", size=20)),
                          ("guesses", made("b", lambda i, n: "wrong" if i["kind"] == "never" else "right"))):
            with self.subTest(name):
                self.assertEqual(self.verdict(base, new), "KEEP")
        self.assertEqual(self.verdict(base, made("b", lambda i, n: "right", voice_up=False)), "NO DECISION")

    def test_a_fall_in_one_group_stops_a_win_and_a_win_in_one_wording_only_sends_us_to_the_core(self):
        base = made("a", lambda i, n: "wrong" if i["kind"] in ("changed", "told", "list", "premise", "clash") else "right")
        self.assertEqual(self.verdict(base, made("b", lambda i, n: "wrong" if i["kind"] in ("why", "calm", "work") and i["family"] % 2 else "right")), "KEEP")
        tuned = made("b", lambda i, n: "wrong" if i["kind"] in ("changed", "told", "list", "premise", "clash") else "right")
        tuned["passes"][3] = made("b", lambda i, n: "right")["passes"][3]
        self.assertEqual(self.verdict(base, tuned), "FIX THE CORE")  # wins in neutral words only
        ours = made("b", lambda i, n: "right")
        ours["passes"][3] = made("b", lambda i, n: "wrong" if i["kind"] in ("changed", "told", "list", "premise", "clash") else "right")["passes"][3]
        self.assertEqual(self.verdict(base, ours), "FIX THE CORE")  # wins on our prompt only

    def test_nothing_is_decided_before_the_reader_is_done_or_when_the_reader_disagrees_with_the_code(self):
        base, new = made("a", lambda i, n: "read"), made("b", lambda i, n: "right")
        self.assertEqual(self.verdict(base, new, marked={}), "NO DECISION")
        self.assertEqual(self.verdict(new, made("c", lambda i, n: "right"), marked={}), "NO DECISION")
        self.assertEqual(self.verdict(new, made("c", lambda i, n: "right"), agree=0.5), "NO DECISION")

    def test_runs_that_differ_in_items_prompt_or_kernel_are_refused(self):
        for what in ("items_sha256", "prompt_sha256", "kernel_sha256"):
            with self.subTest(what), self.assertRaises(ValueError):
                self.verdict(made("a", lambda i, n: "right"), made("b", lambda i, n: "right", **{what: "other"}))

    def test_a_difference_is_resampled_by_family_so_one_story_is_not_many_proofs(self):
        rows = [{"kind": "told", "family": f, "id": f"{f}-{n}", "says": "right" if f else "wrong"} for f in range(4) for n in range(10)]
        better = [{**r, "says": "right"} for r in rows]
        got = bench.paired(rows, better)
        self.assertAlmostEqual(got["diff"], 0.25)
        self.assertEqual(got["ci"][0], 0)  # one family in four moved: no resample of families can rule out luck
        self.assertEqual(got["items"], 40)
        self.assertGreater(got["mde"], noise.Z * 0.1)


class ReadingTests(unittest.TestCase):
    def test_the_reader_sees_what_code_cannot_decide_and_some_it_did_never_the_model(self):
        with tempfile.TemporaryDirectory() as folder:
            files = []
            for name, says in (("model-one", "read"), ("model-two", "right")):
                files.append(str(Path(folder) / f"{name}.json"))
                Path(files[-1]).write_text(json.dumps(made(name, lambda i, n, says=says: says)))
            runs = [json.loads(Path(f).read_text()) for f in files]
            left = bench.to_read(runs, ITEMS, {}, audit=5)
            undecided = sum(bench.judge(i, "Hm.") == "read" for i in ITEMS)
            self.assertEqual(len(left), undecided + 5)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(bench.read(files, ITEMS, 5, ask_=mock.Mock(side_effect=["x", "r", "w", "q"])), 2)
                self.assertNotIn("model-", out.getvalue())
            marked = bench.marks(files[0])
            self.assertEqual(sorted(m["mark"] for m in marked.values()), ["right", "wrong"])
            self.assertEqual(len(bench.to_read(runs, ITEMS, marked, audit=5)), undecided + 5 - 2)


if __name__ == "__main__":
    unittest.main()
