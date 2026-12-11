"""The tap on Pocket's attention and the one generation at a time, on a fake model. Loads no model.

Run with `make test-align` in services.
"""
import threading
import time
import unittest
from unittest import mock

import align
import app
import numpy as np

LAYERS, HEADS, WIDTH = 6, 16, 64
rng = np.random.default_rng(0)


def step(tap, ids, q, k):
    """One model step as Pocket runs it: the conditioner once, then the rope once a layer."""
    tap._text(None, (np.array([ids], dtype=int),), None)
    for layer in range(LAYERS):
        tap._rope(None, None, (q[layer][None], k[layer][None]))


def prompt(tap, ids):
    """Prompt the tap with the ids; return the keys each layer gave their tokens."""
    keys = rng.normal(size=(LAYERS, len(ids), HEADS, WIDTH))
    step(tap, ids, rng.normal(size=keys.shape), keys)
    return keys


def frame(tap, keys, token):
    """One audio frame whose two read heads attend to the token, the others anywhere."""
    q = rng.normal(size=(LAYERS, 1, HEADS, WIDTH))
    for layer, head in align.HEADS:
        q[layer, 0, head] = 50 * keys[layer, token, head]
    step(tap, [], q, rng.normal(size=q.shape))


class TapTest(unittest.TestCase):
    def setUp(self):
        self.model = mock.Mock()
        self.tap = app.Tap(self.model)

    def test_it_hooks_the_conditioner_and_the_shared_rope(self):
        lm = self.model.flow_lm
        lm.conditioner.register_forward_hook.assert_called_once_with(self.tap._text)
        lm.transformer.rope.register_forward_hook.assert_called_once_with(self.tap._rope)

    def test_a_prompt_gives_its_ids_and_no_row(self):
        prompt(self.tap, [5, 6, 7])
        self.assertEqual(self.tap.prompts, [[5, 6, 7]])
        self.assertEqual(len(self.tap.rows), 0)

    def test_each_frame_gives_one_row_over_the_tokens_peaked_where_the_heads_attend(self):
        keys = prompt(self.tap, [5, 6, 7])
        for token in (0, 2, 2, 1):
            frame(self.tap, keys, token)
        self.assertEqual([int(np.argmax(row)) for row in self.tap.rows], [0, 2, 2, 1])
        for row in self.tap.rows:
            self.assertEqual(row.shape, (3,))
            self.assertAlmostEqual(row.sum(), 1.0)
            self.assertGreater(row.max(), 0.9)

    def test_a_row_is_the_mean_of_the_two_heads(self):
        keys = prompt(self.tap, [5, 6])
        q = np.zeros((LAYERS, 1, HEADS, WIDTH))
        (layer, head), _ = align.HEADS
        q[layer, 0, head] = 50 * keys[layer, 1, head]  # one head on the second token, one flat
        step(self.tap, [], q, q)
        np.testing.assert_allclose(self.tap.rows[0], [0.25, 0.75], atol=1e-6)

    def test_steps_before_any_prompt_give_nothing(self):
        # The voice's own prompt: no text ids, many steps at once.
        many = rng.normal(size=(LAYERS, 9, HEADS, WIDTH))
        step(self.tap, [], many, many)
        frame(self.tap, many, 0)
        self.assertEqual((self.tap.prompts, len(self.tap.rows)), ([], 0))

    def test_a_second_prompt_is_kept_beside_the_first(self):
        prompt(self.tap, [5, 6])
        frame(self.tap, prompt(self.tap, [7, 8, 9]), 2)
        self.assertEqual(self.tap.prompts, [[5, 6], [7, 8, 9]])
        self.assertEqual(int(np.argmax(self.tap.rows[0])), 2)

    def test_start_forgets_the_generation_before(self):
        frame(self.tap, prompt(self.tap, [5, 6]), 0)
        self.tap.start()
        self.assertEqual((self.tap.prompts, len(self.tap.rows)), ([], 0))


class OneGenerationAtATimeTest(unittest.TestCase):
    def test_two_requests_cannot_interleave_their_rows(self):
        seen = {"one": [], "two": []}

        def generate(state, text, stop):
            for _ in range(5):
                app._tap.rows.append(text)  # as the hook would, on the one shared model
                time.sleep(0.002)
                yield text

        def speak(text):
            for _ in app.frames(text, "azelma"):
                seen[text] += app._tap.rows

        with mock.patch.object(app, "_model", mock.Mock(generate_audio_stream=generate)), \
                mock.patch.object(app, "state", lambda voice: None), \
                mock.patch.object(app, "_tap", app.Tap(mock.Mock())):
            threads = [threading.Thread(target=speak, args=(text,)) for text in seen]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual({text: set(rows) for text, rows in seen.items()},
                         {"one": {"one"}, "two": {"two"}})

    def test_a_closed_stream_ends_pockets_threads_before_the_next_generation(self):
        # Pocket's generating thread runs on after a close until its stream is drained: its last
        # step would put a stray row in the next generation's.
        log = []

        def generate(state, text, stop):
            for i in range(3):
                yield i
                if stop.is_set():
                    break
            log.append("ended")

        with mock.patch.object(app, "_model", mock.Mock(generate_audio_stream=generate)), \
                mock.patch.object(app, "state", lambda voice: None), \
                mock.patch.object(app, "_tap", app.Tap(mock.Mock())):
            stream = app.frames("Hello there.", "azelma")
            next(stream)
            stream.close()
            self.assertEqual(log, ["ended"])
            self.assertTrue(app._generating.acquire(blocking=False))  # and the next may start
            app._generating.release()


if __name__ == "__main__":
    unittest.main()
