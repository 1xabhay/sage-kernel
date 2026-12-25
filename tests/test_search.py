"""Web search: which lines ask the web, what leaves the Mac, and the turn answered from what came back."""

import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from sage import policy
from sage.adapters import search
from sage.journal import Journal
from sage.kernel import Kernel

SURE = {"medium": "speech", "confidence": 0.95}


class Asks(unittest.TestCase):
    def test_questions_about_fresh_or_outside_facts_ask_the_web(self):
        for line in ("What's the weather like today?", "Who won the game last night?", "Who is Taylor Swift?",
                     "Can you look up when the next eclipse is?", "What's the latest news?",
                     "When does the new Zelda come out?", "Search for pasta recipes."):
            with self.subTest(line):
                self.assertTrue(policy.needs_search(line, SURE, ()))
        # The voice sends no confidence: a whole question still asks the web.
        self.assertTrue(policy.needs_search("What's the weather like today?", {"medium": "speech"}, ()))

    def test_talk_with_sage_itself_does_not(self):
        for line in ("How are you?", "What's your name?", "I love the news.", "Do you like music?",
                     "What did you just say?", "Thanks!", "Who are you?", "What is it?", "What was I doing?",
                     # replay, 11-09: asked about its own words, Sage searched the web (a Bible verse came back)
                     "What were you talking about when you said that about tomorrow?",
                     "Why were you thinking about this weekend?"):
            with self.subTest(line):
                self.assertEqual(policy.needs_search(line, SURE, ()), "")

    def test_weather_in_a_place_and_did_you_search_ask_the_web(self):  # Mac, 2026-12-24
        for line in ("I want you to know about today. weather in Philadelphia.", "Weather in Lisbon.",
                     "So did you do the search on Christmas?", "Did you look up the game?"):
            with self.subTest(line):
                self.assertTrue(policy.needs_search(line, VOICE, ()))
        self.assertIn("Philadelphia", policy.needs_search("weather in Philadelphia.", VOICE, ()))
        self.assertEqual(policy.needs_search("I like the weather here.", VOICE, ()), "")

    def test_a_search_word_inside_heard_lyrics_is_no_request(self):  # replay, 11-05: a song's line said "Google"
        line = "Spent a couple tickets on the bag and Google got a top five, then she took the long way home."
        self.assertEqual(policy.needs_search(line, SURE, ()), "")
        self.assertTrue(policy.needs_search("Please google the opening hours of the library.", SURE, ()))

    def test_a_line_that_may_be_misheard_never_leaves_the_mac(self):
        self.assertEqual(policy.needs_search("what's the weather today", None, ()), "")  # unfinished
        self.assertEqual(policy.needs_search("What's the weather today?", {"medium": "speech", "confidence": 0.4}, ()), "")
        self.assertTrue(policy.needs_search("what's the weather today", {"medium": "text"}, ()))

    def test_a_kernel_note_is_not_a_question(self):
        self.assertEqual(policy.needs_search("[The person is back. Who is it?]", SURE, ()), "")

    def test_names_the_person_told_sage_stay_home(self):
        facts = ("Their name is Mika.", "Their sister Kayla lives in Leeds.")
        query = policy.needs_search("What's the news in Leeds for Kayla today?", SURE, facts)
        self.assertTrue(query)
        self.assertNotIn("Kayla", query)
        self.assertNotIn("Leeds", query)  # a place in a fact goes too: a rule cannot tell it from a name
        self.assertIn("news", query)
        self.assertEqual(policy.needs_search("Who is Mika?", SURE, facts), "")  # nothing left to ask
        self.assertNotIn("Mika", policy.needs_search("What's the weather for Mika's run today?", SURE, facts))

    def left(self, fact, line):
        return policy.needs_search(line, SURE, (fact,)).lower()

    def test_a_name_stays_home_whatever_its_case_in_the_record_or_the_line(self):
        """A record is the line as it was heard or typed, which may hold no capital letter."""
        for fact in ("my name is abhay", "My name's Abhay.", "the names abhay people get it wrong", "my name is uh abhay you got that",
                     "hey sage call me abhay please", "i'm called abhay", "i\u2019m called abhay", "I am called ABHAY.",
                     "Their name is Abhay.", "their name is abhay", "my name is robert but call me abhay"):
            for said in ("abhay", "Abhay", "ABHAY", "abhay's", "Abhay\u2019s"):
                with self.subTest(fact=fact, said=said):
                    query = self.left(fact, f"What's the weather for {said} run in Oslo today?")
                    self.assertNotIn("abhay", query)
                    self.assertIn("weather for run in oslo today", query)

    def test_a_name_of_more_than_one_word_goes_whole_and_so_does_one_that_is_a_common_word(self):
        for fact in ("my name is abhay kumar", "call me abhay kumar and turn it down", "my name is abhay kumar singh"):
            with self.subTest(fact):
                self.assertEqual(self.left(fact, "What's the weather for abhay kumar today?"), "what's the weather for today?")
        self.assertNotIn("will", self.left("my name is will smith", "What's the news about will smith today?"))

    def test_words_that_are_no_name_stay_in_the_search(self):
        line = "What's the latest weather news for later dinner back in the film when it is ready tomorrow?"
        for fact in ("call me later", "Call me when dinner is ready.", "call me back tomorrow", "call me if the weather is bad",
                     "I forgot the name of the film.", "my name is abhay and the weather is bad", "My name is Abhay. Dinner is ready."):
            with self.subTest(fact):
                self.assertEqual(self.left(fact, line), line.lower())

    def test_too_much_is_taken_out_rather_than_a_name_left_in(self):
        """Accepted: with no full stop, a word close behind the name cannot be told from a surname, so it goes too."""
        self.assertEqual(self.left("my name is abhay show me the news", "What's the news on the show today?"),
                         "what's the news on the today?")


class Turn(unittest.TestCase):
    def kernel(self, found):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        prompts, asked = [], []

        def decide(prompt, heard):  # offers as told: a bare yes after a reply that asked nothing needs no model
            prompts.append(prompt)
            said = "Want me to look that up?" if policy.OFFER_SEARCH in prompt.context[-1]["content"] else "Sunny."
            heard(json.dumps({"reply": said}))
            return json.dumps({"reply": said})

        def look(query):
            asked.append(query)
            return found(query)
        kernel = Kernel(Journal(Path(directory.name) / "k.sqlite3"), decide, search=look)
        kernel.hello("reachy", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}})
        return kernel, prompts, asked

    def ask(self, kernel, text, turn_id="r1", input=SURE, addressed=True, speaker="owner"):
        kernel.event("reachy", {"kind": "submitted", "turn_id": turn_id, "text": text, "input": input},
                     addressed=addressed, speaker=speaker)
        deadline = time.monotonic() + 5
        while kernel.state.turn.status == "active" and time.monotonic() < deadline:
            time.sleep(0.01)

    def test_the_answer_is_written_from_what_the_web_said_and_the_notes_are_kept(self):
        kernel, prompts, asked = self.kernel(lambda q: ["metoffice.gov.uk: Today sunny, 21 C, light wind."])
        self.ask(kernel, "What's the weather like today?")
        self.assertEqual(asked, ["What's the weather like today?"])
        self.assertIn("Today sunny, 21 C", prompts[-1].context[-1]["content"])
        self.assertIn("found on the web", prompts[-1].context[-1]["content"])
        self.assertEqual(kernel.state.topic, "What's the weather like today?")  # journaled, with its source

    def test_a_body_that_says_no_search_never_has_its_lines_sent_to_the_web(self):
        """A notebook page whose file must not leave the machine: asked to look something up, the kernel
        answers from the model alone, and the other body's lines are searched as before."""
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        kernel.hello("page", {"protocols": [1], "manifest": {"senses": [], "tools": [], "search": False}})
        kernel.event("page", {"kind": "submitted", "turn_id": "p1", "text": "Search for my landlord's phone number.",
                              "input": {"medium": "text"}})
        deadline = time.monotonic() + 5
        while policy.lane(kernel.state, "page").status == "active" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((asked, len(prompts)), ([], 1))
        self.ask(kernel, "What's the weather like today?")
        self.assertEqual(asked, ["What's the weather like today?"])

    def test_the_prompt_says_sage_can_look_things_up_only_where_it_can(self):  # §39 B
        kernel, prompts, _ = self.kernel(lambda q: [])
        self.ask(kernel, "How are you?")
        self.assertIn(policy.WEB, prompts[-1].system)
        kernel.hello("reachy", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": [], "search": False}})
        self.ask(kernel, "How are you?", turn_id="r2")
        self.assertNotIn(policy.WEB, prompts[-1].system)
        kernel.hello("reachy", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}})
        kernel.search = None  # a kernel with no search at all
        self.ask(kernel, "How are you?", turn_id="r3")
        self.assertNotIn(policy.WEB, prompts[-1].system)

    def test_search_in_a_manifest_is_true_or_false_and_the_kernel_says_it_heeds_it(self):
        kernel, _, _ = self.kernel(lambda q: [])
        self.assertIn("search", kernel.health()["features"])
        with self.assertRaises(policy.Refused):
            kernel.hello("page", {"protocols": [1], "manifest": {"senses": [], "tools": [], "search": "no"}})

    def test_a_line_that_needs_no_web_is_not_searched(self):
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, "How are you?")
        self.assertEqual(asked, [])
        self.assertEqual(len(prompts), 1)

    def test_nothing_found_or_a_failed_search_still_answers(self):
        def down(query):
            raise OSError("research is down")
        for found in (lambda q: [], down):
            with self.subTest(found):
                kernel, prompts, _ = self.kernel(found)
                self.ask(kernel, "Who won the game last night?")
                self.assertEqual(len(prompts), 1)
                self.assertNotIn("found on the web", prompts[-1].context[-1]["content"])
                self.assertEqual(kernel.state.exchanges[-1].reply, "Sunny.")

    def test_a_turn_stopped_while_searching_never_reaches_the_model(self):
        started, release, searching = threading.Event(), threading.Event(), []

        def slow(query):
            searching.append(threading.current_thread())
            started.set()
            release.wait(5)
            return ["bbc.co.uk: a score."]
        kernel, prompts, _ = self.kernel(slow)
        kernel.event("reachy", {"kind": "submitted", "turn_id": "r1", "text": "Who won the game last night?",
                                "input": SURE}, addressed=True, speaker="owner")
        self.assertTrue(started.wait(5))
        kernel.event("reachy", {"kind": "stop", "turn_id": "r1"})
        release.set()
        searching[0].join(5)  # the turn's own thread: it ends once the kernel has dropped what came back
        self.assertEqual((prompts, kernel.state.topic), ([], ""))  # the stopped turn kept no notes either


VOICE = {"medium": "speech"}  # as the robot sends a line: no confidence
LOOK_UP_LINE = "Sage, can you look up the weather in Lisbon tomorrow?"
INCIDENT = "Yeah, kind of. Can you a web search and find me everything about that recently happened?"


class Sure(unittest.TestCase):
    """A search runs only when Sage is sure the line asked it: said to Sage, and in the owner's voice or heard
    SURE. Otherwise the model is told to offer, and a yes on the next line runs the held query (§36)."""

    kernel, ask = Turn.kernel, Turn.ask

    def offered(self, prompt):
        return policy.OFFER_SEARCH in prompt.context[-1]["content"]

    def test_the_overheard_incident_line_is_not_searched_and_sage_offers(self):  # robot, 2026-12-24
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, INCIDENT, input=VOICE, speaker="unknown")
        self.assertEqual(asked, [])
        self.assertTrue(self.offered(prompts[-1]))

    def test_the_same_line_in_the_owners_voice_said_to_sage_is_searched(self):
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, INCIDENT, input=VOICE, speaker="owner")
        self.assertEqual(len(asked), 1)
        self.assertFalse(self.offered(prompts[-1]))

    def test_an_owner_line_not_said_to_sage_is_not_searched(self):
        kernel, _, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, INCIDENT, input=VOICE, speaker="owner", addressed=False)
        self.assertEqual(asked, [])

    def test_a_clear_line_in_an_unknown_voice_is_offered_not_searched(self):
        """Heard right is not said by the owner: a 0.99 "Sage, look up ..." from a TV or a guest is offered (§38)."""
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, LOOK_UP_LINE, input={"medium": "speech", "confidence": 0.99}, speaker="unknown")
        self.assertEqual(asked, [])
        self.assertEqual(sum(map(self.offered, prompts)), 1)

    def test_a_clear_line_in_the_owners_voice_or_typed_is_searched(self):
        for input, speaker in (({"medium": "speech", "confidence": 0.99}, "owner"), ({"medium": "text"}, "unknown")):
            with self.subTest(input):
                kernel, _, asked = self.kernel(lambda q: ["x"])
                self.ask(kernel, LOOK_UP_LINE, input=input, speaker=speaker)
                self.assertEqual(len(asked), 1)

    def test_a_yes_after_the_offer_searches_the_held_query(self):
        for yes in ("Yes.", "yeah please", "Sure, go ahead.", "Yeah, why not?", "Sure, why not.", "Go for it.",
                    "Yes please."):
            with self.subTest(yes):
                kernel, prompts, asked = self.kernel(lambda q: ["x"])
                self.ask(kernel, INCIDENT, input=VOICE, speaker="unknown")
                self.ask(kernel, yes, turn_id="r2", input=VOICE, speaker="unknown")
                self.assertEqual(len(asked), 1)
                self.assertIn("web search", asked[0])
                self.assertFalse(self.offered(prompts[-1]))
                self.assertIn("found on the web", prompts[-1].context[-1]["content"])

    def test_a_no_or_anything_else_after_the_offer_searches_nothing_and_drops_it(self):
        for other in ("No.", "Never mind, how are you?", "Not now.", "Why?"):
            with self.subTest(other):
                kernel, _, asked = self.kernel(lambda q: ["x"])
                self.ask(kernel, INCIDENT, input=VOICE, speaker="unknown")
                self.ask(kernel, other, turn_id="r2", input=VOICE, speaker="unknown")
                self.ask(kernel, "Yes.", turn_id="r3", input=VOICE, speaker="unknown")  # dropped: a later yes runs nothing
                self.assertEqual(asked, [])


    def test_an_offer_after_an_offer_is_not_told_to_ask_no_question(self):
        """Its last reply asked (the offer): the asked_last note would forbid the next offer's question."""
        kernel, prompts, asked = self.kernel(lambda q: ["x"])
        self.ask(kernel, INCIDENT, input=VOICE, speaker="unknown")
        self.ask(kernel, "What's the latest news about the Mars mission?", turn_id="r2", input=VOICE, speaker="unknown")
        self.assertEqual(asked, [])
        self.assertTrue(self.offered(prompts[-1]))
        self.assertNotIn(policy.REPAIRS["asked_last"], prompts[-1].context[-1]["content"])

class Adapter(unittest.TestCase):
    def serve(self, reply, delay=0.0):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                time.sleep(delay)
                body = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", seen

    def test_it_posts_the_query_and_returns_capped_passages(self):
        url, seen = self.serve({"topic": "q", "passages": ["a" * 900] + [f"p{n}" for n in range(20)]})
        passages = search.provider(url)("Who won?")
        self.assertEqual(seen, [("/search", {"q": "Who won?"})])
        self.assertEqual(len(passages), search.MAX_PASSAGES)
        self.assertEqual(len(passages[0]), 600)

    def test_a_slow_search_gives_up_within_its_budget(self):
        url, _ = self.serve({"passages": ["late"]}, delay=0.4)
        started = time.monotonic()
        with self.assertRaises(OSError):
            search.provider(url, timeout=0.1)("Who won?")
        self.assertLess(time.monotonic() - started, 0.35)

    def test_only_this_machine_over_plain_http(self):
        for url in ("http://example.com:8783", "ftp://127.0.0.1", "http://127.0.0.1:8783/path"):
            with self.subTest(url), self.assertRaises(ValueError):
                search.provider(url)


if __name__ == "__main__":
    unittest.main()


# Mac, 2026-12-24 evening (§39 Lane A): the lines as heard, in order, from an unknown voice, said to Sage.
CHRISTMAS = ("How are you?", "Or you know what it is today?", "Yeah, why not?",
             "Code: Claude is waiting for your input.", "Oh, that was a mistake, ignore that.",
             "So did you do the search on Christmas?", "I want you to know about today.",
             "I want you to know about today. weather in Philadelphia.")
STALE = tuple(f"Old passage {n}: browsing data, cleared." for n in range(4))  # not the journal's text


class Christmas(unittest.TestCase):
    """The replay of §39: a day-old card (the whole search line as topic, 4 passages, notes_idle 2) on the
    checkpoint, then tonight's lines."""

    def test_the_old_card_is_never_shown_the_yes_searches_and_the_weather_is_offered(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        journal = Journal(Path(directory.name) / "k.sqlite3")
        state, rows = policy.take_notes(policy.Companion(), "reachy", INCIDENT, STALE)
        journal.append(rows, replace(state, notes_idle=2), 0.0)
        prompts, asked = [], []

        def decide(prompt, heard):
            prompts.append(prompt)
            said = "Want me to look that up?" if policy.OFFER_SEARCH in prompt.context[-1]["content"] else "Okay."
            heard(json.dumps({"reply": said}))
            return json.dumps({"reply": said})

        def look(query):
            asked.append(query)
            return ["Fresh: the answer."]
        kernel = Kernel(journal, decide, search=look)
        kernel.hello("reachy", {"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}})
        offers, carded = [], 0
        for n, line in enumerate(CHRISTMAS):
            Turn.ask(self, kernel, line, turn_id=f"c{n}", input=VOICE, speaker="unknown")
            content = prompts[-1].context[-1]["content"]
            carded += any(p in content for p in STALE) or f"[Notes on {INCIDENT}" in content
            offers.append(policy.OFFER_SEARCH in content)
        self.assertEqual(carded, 0)
        self.assertEqual(asked, [CHRISTMAS[1]])  # the yes ran the held query, and nothing else left
        self.assertTrue(offers[1])
        self.assertTrue(offers[-1])
