"""Arm E (preregistered.md §32): owner lines ride on the newest line by meaning as well as by word. No model here:
the embedder is a toy that knows two topics."""

import hashlib
import io
import json
import math
import unittest
import urllib.error
from contextlib import redirect_stderr
from datetime import UTC, datetime

from evals import long_horizon
from sage import policy
from sage.adapters import model
from sage.policy import Companion

DAY, T0 = 86400.0, datetime(2027, 1, 4, tzinfo=UTC).timestamp()
TODAY = datetime.fromtimestamp(T0 + 60 * DAY, UTC)
FOOD = ("meat", "steak", "vegan", "dinner", "restaurant", "food", "pork", "chicken")
MEAT = "I don't do meat, not since college."
ASK = "Book a table at the steakhouse for Friday."
DISHES = ("Pork buns were great.", "Chicken soup again.", "Vegan tacos downtown.", "That restaurant closed.",
          "Dinner went late.", "Food truck parked outside.")


def toy(text: str) -> list[float]:
    """Food, weather, and a little of everything."""
    lower = text.lower()
    return [float(any(w in lower for w in FOOD)), float(any(w in lower for w in ("rain", "bus"))), 0.1]


class Toy:
    def __init__(self, fail: bool = False):
        self.fail, self.calls = fail, []

    def __call__(self, texts):
        self.calls.append(list(texts))
        return None if self.fail else [toy(t) for t in texts]


def said(id, text, day):
    return {"id": id, "who": "owner", "kind": "said", "text": text, "at": T0 + day * DAY, "from": None}


def facts(*old):
    """`old` said long ago, then a fortnight of rain lately, enough to fill the block."""
    lines = [said(n, text, n) for n, text in enumerate(old, 1)]
    return tuple(lines + [said(100 + n, f"Rain hit the bus stop {n}.", 45 + n) for n in range(14)])


def rode(lines, embed=None, ask=ASK):
    state = policy.submit(Companion(facts=lines), "reachy", "r1", ask, {}, False)[0]
    return policy._recalled(state, TODAY, embed)


class ByMeaning(unittest.TestCase):
    def test_the_fixture_shares_no_word(self):
        self.assertFalse(set(policy._terms(ASK)) & set(policy._terms(MEAT)))

    def test_a_line_near_by_meaning_rides_with_no_word_in_common(self):
        lines = facts(MEAT)
        self.assertNotIn("meat", rode(lines))
        self.assertIn(MEAT, rode(lines, Toy()))

    def test_through_the_prompt(self):
        state = policy.submit(Companion(facts=facts(MEAT)), "reachy", "r1", ASK, {}, False)[0]
        prompt = policy.compile_prompt(state, "reachy", {"senses": ("speech",), "tools": ()}, TODAY, Toy())
        self.assertIn(MEAT, prompt.context[-1]["content"])

    def test_the_limits_hold(self):
        shown = rode(facts(*DISHES), Toy())
        self.assertEqual(sum(d in shown for d in DISHES), policy.RECALL_EXTRA)
        self.assertLessEqual(len(shown), policy.RECALL_CHARS + 2)

    def test_word_matches_keep_their_place_beside_meaning(self):
        tables = tuple(f"The table wobbles, leg {n}." for n in range(3))
        shown = rode(facts(*DISHES, *tables), Toy())
        self.assertTrue(any(t in shown for t in tables), shown)
        self.assertTrue(any(d in shown for d in DISHES), shown)
        self.assertLessEqual(len(shown), policy.RECALL_CHARS + 2)

    def test_identical_lines_count_once(self):
        shown = rode(facts(MEAT, MEAT, MEAT, MEAT, "Vegan tacos downtown.", "Pork buns were great."), Toy())
        self.assertEqual(shown.count("meat"), 1, shown)
        self.assertIn("tacos", shown)
        self.assertIn("buns", shown)

    def test_a_failed_embedder_leaves_mains_lines(self):
        for lines in (facts(MEAT), facts(*DISHES), facts(MEAT, "The table wobbles.")):
            self.assertEqual(rode(lines, Toy(fail=True)), rode(lines))

    def test_a_line_not_yet_embedded_is_passed_over(self):
        def half(texts):
            return [toy(t) if n % 2 == 0 else None for n, t in enumerate(texts)]
        self.assertLessEqual(len(rode(facts(*DISHES), half)), policy.RECALL_CHARS + 2)

    def test_a_guests_line_never_rides_by_meaning(self):
        lines = facts() + ({**said(99, MEAT, 1), "who": "unknown"},)
        self.assertNotIn("meat", rode(lines, Toy()))


class Opener:
    """Ollama's /api/embed, or its failure, with no network."""
    def __init__(self, error=None):
        self.error, self.bodies = error, []

    def open(self, request, timeout):
        if self.error:
            raise self.error
        body = json.loads(request.data)
        self.bodies.append(body)
        assert request.full_url.endswith("/api/embed") and timeout <= model.EMBED_TIMEOUT_S
        return io.BytesIO(json.dumps({"embeddings": [toy(t) for t in body["input"]]}).encode())


def embedder(error=None, **more):
    made = model.Embedder("http://localhost:11434", "all-minilm", **more)
    made.opener = Opener(error)
    return made


class Embedder(unittest.TestCase):
    def test_off_when_unset(self):
        self.assertIsNone(model.embedder({"SAGE_MODEL_URL": "http://localhost:11434"}))
        self.assertIsInstance(model.embedder({"SAGE_MODEL_URL": "http://localhost:11434", "SAGE_EMBED_MODEL": "all-minilm"}),
                              model.Embedder)

    def test_local_only(self):
        with self.assertRaises(ValueError):
            model.Embedder("http://example.com:11434", "all-minilm")

    def test_vectors_are_kept_by_sha256_of_the_text(self):
        made = embedder()
        self.assertEqual(made(["Hi", "Hi", "Rain"]), [toy("Hi"), toy("Hi"), toy("Rain")])
        self.assertEqual(made.opener.bodies, [{"model": "all-minilm", "input": ["Hi", "Rain"]}])
        self.assertEqual(made.cache[hashlib.sha256(b"Hi").hexdigest()], toy("Hi"))
        made.opener.error = AssertionError("no second call")
        self.assertEqual(made(["Rain"]), [toy("Rain")])

    def test_a_long_list_is_embedded_over_several_turns(self):
        made = embedder(batch=2)
        self.assertEqual(made(["a", "b", "c"]), [toy("a"), toy("b"), None])
        self.assertEqual(made(["a", "b", "c"]), [toy("a"), toy("b"), toy("c")])

    def test_a_failure_gives_none_and_is_said_once(self):
        made, err = embedder(TimeoutError("slow")), io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(made(["Hi"]))
            self.assertIsNone(made(["Hi"]))
        self.assertEqual(err.getvalue().count("\n"), 1, err.getvalue())

    def test_a_model_that_is_not_pulled_gives_none(self):
        missing = urllib.error.HTTPError("http://localhost:11434/api/embed", 404, "model not found", {}, None)
        with redirect_stderr(io.StringIO()):
            self.assertIsNone(embedder(missing)(["Hi"]))

    def test_cosine(self):
        self.assertAlmostEqual(policy._cosine([1.0, 0.0], [1.0, 1.0]), 1 / math.sqrt(2))
        self.assertEqual(policy._cosine([0.0, 0.0], [1.0, 1.0]), 0.0)


class Gate(unittest.TestCase):
    def test_the_gate_reads_vectors_by_sha256_and_stops_clearly_without_one(self):
        cache = {hashlib.sha256(b"Hi").hexdigest(): [1.0, 0.0]}
        self.assertEqual(long_horizon.cached(cache)(["Hi"]), [[1.0, 0.0]])
        with self.assertRaises(SystemExit) as stop:
            long_horizon.cached(cache)(["Bye"])
        self.assertIn("--cache-write", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
