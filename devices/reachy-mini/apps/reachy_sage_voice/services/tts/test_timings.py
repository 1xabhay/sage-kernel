"""The streamed words' timings, on a fake model. Loads no model.

With them the tap on Pocket's attention they come from, and the one generation at a time.

Run with `make test-align` in services.
"""
import base64
import json
import threading
import time
import unittest
from unittest import mock

import align
import app
import numpy as np
from fastapi.testclient import TestClient

LAYERS, HEADS, WIDTH = 6, 16, 64
rng = np.random.default_rng(0)
FRAME = 1920  # samples: 80 ms at 24 kHz
LOUD, QUIET = np.full(FRAME, 0.1, "float32"), np.zeros(FRAME, "float32")
# A token's id is its place here.
PIECES = ["▁Hello", "▁there", ",", "▁friend", ".", "▁Good", "▁night"]
HELLO, HELLO_IDS = "Hello there, friend.", [0, 1, 2, 3, 4]
NIGHT, NIGHT_IDS = "Good night.", [5, 6, 4]
# Two quiet frames, then each word's frames, two more quiet ones, and the row with no audio.
SAID = [HELLO_IDS, *[(QUIET, [0])] * 2, *[(LOUD, [0])] * 3, (LOUD, [1]), (LOUD, [2]),
        *[(LOUD, [3])] * 2, (LOUD, [4]), *[(QUIET, [4])] * 2, 4]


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


class Tokenizer:
    """Pocket's tokenizer, as far as the service uses it."""

    def id_to_token(self, i):
        return PIECES[i]

    def decode(self, ids):
        return "".join(PIECES[i] for i in ids).replace("▁", " ").strip()


def pocket(scripts):
    """Return a generate_audio_stream that plays each text's script, feeding the tap as hooks do.

    In a script a list is a prompt's ids, (audio, tokens) a chunk and the token each of its
    frames attends to, and a number a row with no audio.
    """
    def generate(state, text, stop):
        for item in scripts[text]:
            if isinstance(item, list):
                app._tap.prompts.append(item)
                tokens = np.eye(len(item))
            elif isinstance(item, int):
                app._tap.rows.append(tokens[item])
            else:
                app._tap.rows.extend(tokens[t] for t in item[1])
                yield mock.Mock(numpy=mock.Mock(return_value=item[0]))
    return generate


def caption(text, scripts, tokenizer=None):
    """Return the lines POST /dev/captioned_speech streams for the text, and the tap after it."""
    model = mock.Mock(generate_audio_stream=pocket(scripts))
    model.flow_lm.conditioner.tokenizer.tokenizer = tokenizer or Tokenizer()
    with mock.patch.object(app, "_model", model), mock.patch.object(app, "state", lambda v: None), \
            mock.patch.object(app, "_tap", app.Tap(mock.Mock())) as tap:
        r = TestClient(app.app).post("/dev/captioned_speech", json={"input": text})  # no lifespan
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines()], tap


def starts(lines):
    """[(word, start)] in the order sent."""
    return [(t["word"], t["start_time"]) for line in lines for t in line["timestamps"]]


def seconds(line):
    """Return how long the line's audio plays."""
    return len(base64.b64decode(line["audio"])) / 2 / app.RATE


class StreamedTimingsTest(unittest.TestCase):
    def test_starts_come_from_the_rows_not_the_guess(self):
        with self.assertNoLogs("tts"):
            lines, _ = caption(HELLO, {HELLO: SAID})
        self.assertEqual(starts(lines), [("Hello", 0.16), ("there,", 0.4), ("friend.", 0.56)])

    def test_each_start_goes_out_with_the_chunk_it_is_in(self):
        lines, _ = caption(HELLO, {HELLO: SAID})
        self.assertEqual(len(lines), 12)
        before = 0.0
        for line in lines:
            for t in line["timestamps"]:
                self.assertLessEqual(before, t["start_time"])
                self.assertLess(t["start_time"], before + seconds(line))
                self.assertEqual(t["end_time"], round(before + seconds(line), 3))  # provisional
            before += seconds(line)

    def test_the_wire_is_as_the_client_reads_it_and_no_audio_is_lost(self):
        lines, _ = caption(HELLO, {HELLO: SAID})
        for line in lines:
            self.assertEqual(set(line), {"audio", "audio_format", "timestamps"})
            for t in line["timestamps"]:
                self.assertEqual(set(t), {"word", "start_time", "end_time"})
        audio = b"".join(base64.b64decode(line["audio"]) for line in lines)
        self.assertEqual(audio, b"".join(app.pcm16(mock.Mock(numpy=lambda a=a: a))
                                         for a, _ in SAID[1:-1]))

    def test_the_row_after_the_last_frame_is_left_unread(self):
        # It attends to the last word, never opened in the audio: that word still starts at the
        # audio's end, and the row is not taken for a frame's.
        with self.assertNoLogs("tts"):
            lines, tap = caption(HELLO, {HELLO: [HELLO_IDS, (LOUD, [0]), (LOUD, [1]), 3]})
        self.assertEqual(starts(lines), [("Hello", 0.0), ("there,", 0.08), ("friend.", 0.16)])
        self.assertEqual(len(tap.rows), 1)

    def test_words_the_audio_never_reached_go_out_with_the_last_chunk(self):
        lines, _ = caption(HELLO, {HELLO: [HELLO_IDS, (LOUD, [0]), (LOUD, [0]), 0]})
        self.assertEqual([[t["word"] for t in line["timestamps"]] for line in lines],
                         [["Hello"], ["there,", "friend."]])
        self.assertEqual(lines[1]["timestamps"][0], {"word": "there,", "start_time": 0.16,
                                                     "end_time": 0.16})

    def test_a_chunk_of_several_frames_takes_a_row_for_each(self):
        three = np.concatenate([LOUD] * 3)
        lines, _ = caption(HELLO, {HELLO: [HELLO_IDS, (three, [0, 1, 3]), (LOUD, [4]), 4]})
        self.assertEqual([starts([line]) for line in lines],
                         [[("Hello", 0.0), ("there,", 0.08), ("friend.", 0.16)], []])
        self.assertEqual({t["end_time"] for t in lines[0]["timestamps"]}, {0.24})

    def test_the_next_sentence_starts_after_the_audio_before_it(self):
        night = [NIGHT_IDS, (QUIET, [0]), (LOUD, [0]), (LOUD, [1]), 2]
        lines, _ = caption(f"{HELLO} {NIGHT}", {HELLO: SAID, NIGHT: night})
        self.assertEqual(starts(lines)[3:], [("Good", 1.04), ("night.", 1.12)])


class FallbackTest(unittest.TestCase):
    """A sentence that cannot be aligned is timed by the letters' guess, and says why once."""

    GUESS = app.words_spoken(HELLO, app.PAUSE_S + 18 / app.LETTERS_PER_S, 0.0)  # 18 letters

    def fallen(self, script, reason, text=HELLO, more=None, **kw):
        with self.assertLogs("tts", "WARNING") as logs:
            lines, _ = caption(text, {HELLO: script, **(more or {})}, **kw)
        self.assertEqual(len(logs.records), 1, logs.output)  # once a sentence
        said = logs.records[0].getMessage()
        self.assertIn(reason, said)
        self.assertLess(len(said), 100)
        for word in HELLO.split():
            self.assertNotIn(word.strip(",.").lower(), said.lower())  # no sentence text
        return lines

    def test_tokens_that_do_not_spell_their_text(self):
        lower = Tokenizer()
        lower.decode = lambda ids: Tokenizer().decode(ids).lower()
        lines = self.fallen(SAID, "do not spell", tokenizer=lower)
        self.assertEqual(lines[0]["timestamps"], self.GUESS)  # as before: all on the first chunk
        self.assertFalse(any(line["timestamps"] for line in lines[1:]))

    def test_another_number_of_words_prompted(self):
        lines = self.fallen([[0, 1, 2], (LOUD, [0]), (LOUD, [1]), 1], "number of words")
        self.assertEqual(lines[0]["timestamps"], self.GUESS)

    def test_a_second_prompt_of_a_text_pocket_split(self):
        script = [HELLO_IDS, (LOUD, [0]), NIGHT_IDS, (LOUD, [0]), (LOUD, [1]), 2]
        lines = self.fallen(script, "2 prompts")
        self.assertEqual(starts([lines[0]]), [("Hello", 0.0)])  # what was aligned stays
        self.assertEqual(lines[1]["timestamps"], self.GUESS[1:])  # the rest, by the guess
        self.assertEqual(lines[2]["timestamps"], [])

    def test_a_chunk_that_is_not_whole_frames(self):
        lines = self.fallen([HELLO_IDS, (LOUD[:1000], [0]), (LOUD, [1]), 1], "whole frames")
        self.assertEqual(lines[0]["timestamps"], self.GUESS)

    def test_no_row_for_a_frame(self):
        lines = self.fallen([HELLO_IDS, (LOUD, []), (LOUD, [])], "rows ran out")
        self.assertEqual(lines[0]["timestamps"], self.GUESS)

    def test_the_guess_for_the_words_left_never_starts_before_the_chunk_it_goes_out_with(self):
        # 2.4 s on the first word, past where the guess puts the others; then the rows stop.
        lines = self.fallen([HELLO_IDS, *[(LOUD, [0])] * 30, (LOUD, [])], "rows ran out")
        self.assertEqual(lines[-1]["timestamps"], [
            {"word": "there,", "start_time": 2.4, "end_time": 2.4},
            {"word": "friend.", "start_time": 2.4, "end_time": 2.4}])
        self.assertEqual([w for w, _ in starts(lines)], HELLO.split())

    def test_only_that_sentence_falls_back(self):
        night = [NIGHT_IDS, (LOUD, [0]), (LOUD, [1]), 2]
        lines = self.fallen([[0, 1, 2], (LOUD, [0]), (LOUD, [1]), 1], "number of words",
                            text=f"{HELLO} {NIGHT}", more={NIGHT: night})
        self.assertEqual(starts(lines)[3:], [("Good", 0.16), ("night.", 0.24)])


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
