"""The word alignment's rules, on hand-written scores and tokenizer pieces. Loads no model.

Run with `make test-align` in services.
"""
import unittest

import align
import numpy as np

WORDS = ["Hello", "there,", "friend."]


def diagonal(frames_per_word, words=3):
    """Scores where each word in turn holds all the attention for its frames."""
    return np.repeat(np.eye(words), frames_per_word, axis=0)


def run(scores, voiced=None, seconds=None):
    """Every event of the frames fed one by one, then of the finish at the audio's end."""
    aligner = align.Aligner(scores.shape[1])
    voiced = [True] * len(scores) if voiced is None else voiced
    events = [e for row, v in zip(scores, voiced, strict=True) for e in aligner.feed(row, v)]
    return events + aligner.finish(len(scores) * align.FRAME_S if seconds is None else seconds)


def spans(scores, **kw):
    """[(start, end)] per word."""
    return [(w["start_time"], w["end_time"])
            for w in align.stamps([str(i) for i in range(scores.shape[1])], run(scores, **kw), 0.0)]


class HeadsTest(unittest.TestCase):
    def test_the_two_heads_the_spike_measured_most_diagonal(self):
        # bench/LEDGER.md, "Voice word timings": L3H8 and L2H0, (layer, head) from 0.
        self.assertEqual(align.HEADS, ((3, 8), (2, 0)))


class AlignerTest(unittest.TestCase):
    def test_a_clean_diagonal_gives_each_word_its_frames(self):
        self.assertEqual(spans(diagonal(3)), [(0.0, 0.24), (0.24, 0.48), (0.48, 0.72)])

    def test_leading_unvoiced_frames_delay_the_first_word(self):
        scores = np.vstack([diagonal(1)[:1]] * 2 + [diagonal(2)])
        self.assertEqual(spans(scores, voiced=[False, False] + [True] * 6)[0], (0.16, 0.32))

    def test_an_earlier_word_outscoring_the_current_one_never_moves_back(self):
        scores = diagonal(3)
        scores[4] = [0.9, 0.1, 0.0]  # a noisy frame in the middle of the second word
        self.assertEqual(spans(scores), spans(diagonal(3)))

    def test_one_weak_frame_for_the_next_word_does_not_open_it(self):
        scores = diagonal(3)
        scores[1] = [0.6, 0.4, 0.0]
        self.assertEqual(spans(scores), spans(diagonal(3)))

    def test_a_word_that_never_wins_is_still_emitted_in_order(self):
        scores = diagonal(3)
        scores[:, 1] = 0.0  # the middle word is never attended: the third follows the first
        self.assertEqual(spans(scores), [(0.0, 0.48), (0.48, 0.48), (0.48, 0.72)])

    def test_a_later_word_does_not_open_while_the_current_one_is_still_attended(self):
        scores = diagonal(3)
        scores[1] = [0.3, 0.0, 0.7]  # the third word spikes during the first
        self.assertEqual(spans(scores), spans(diagonal(3)))

    def test_every_word_comes_back_exactly_once_whatever_the_scores(self):
        rng = np.random.default_rng(0)
        for words in (1, 2, 7):
            for frames in (0, 1, 30):
                scores = rng.random((frames, words))
                events = run(scores, voiced=rng.random(frames) > 0.3)
                for kind in ("start", "end"):
                    self.assertEqual([i for k, i, _ in events if k == kind], list(range(words)))
                times = [t for _, _, t in events]
                self.assertEqual(times, sorted(times))  # so starts never decrease
                for start, end in spans(scores):
                    self.assertLessEqual(start, end)

    def test_the_last_word_ends_at_the_end_of_the_audio(self):
        self.assertEqual(spans(diagonal(3), seconds=0.75)[-1], (0.48, 0.75))

    def test_words_never_reached_fall_at_the_end_of_the_audio(self):
        scores = diagonal(3)[:5]  # the audio stops in the second word
        self.assertEqual(spans(scores), [(0.0, 0.24), (0.24, 0.4), (0.4, 0.4)])

    def test_no_voiced_frame_puts_every_word_at_the_end(self):
        self.assertEqual(spans(diagonal(1), voiced=[False] * 3), [(0.24, 0.24)] * 3)

    def test_a_frames_events_come_back_when_it_is_fed(self):
        aligner = align.Aligner(3)
        fed = [aligner.feed(row, True) for row in diagonal(2)]
        self.assertEqual(fed, [[("start", 0, 0.0)], [],
                               [("end", 0, 0.16), ("start", 1, 0.16)], [],
                               [("end", 1, 0.32), ("start", 2, 0.32)], []])
        self.assertEqual(aligner.finish(0.5), [("end", 2, 0.5)])

    def test_no_words_no_events(self):
        aligner = align.Aligner(0)
        self.assertEqual(aligner.feed(np.zeros(0), True) + aligner.finish(0.08), [])


class StampsTest(unittest.TestCase):
    def test_the_services_shape_with_the_offset_added(self):
        self.assertEqual(align.stamps(WORDS, run(diagonal(1)), 1.5), [
            {"word": "Hello", "start_time": 1.5, "end_time": 1.58},
            {"word": "there,", "start_time": 1.58, "end_time": 1.66},
            {"word": "friend.", "start_time": 1.66, "end_time": 1.74}])


class WordSpansTest(unittest.TestCase):
    def test_one_piece_a_word(self):
        self.assertEqual(align.word_spans(["▁Hello", "▁there"], "Hello there"), [0, 1])

    def test_a_word_in_several_pieces(self):
        self.assertEqual(align.word_spans(["▁kett", "le", "▁boil", "ing"], "kettle boiling"),
                         [0, 0, 1, 1])

    def test_punctuation_pieces_stay_with_their_word(self):
        self.assertEqual(align.word_spans(["▁Hello", ",", "▁there", "."], "Hello, there."),
                         [0, 0, 1, 1])

    def test_digits(self):
        self.assertEqual(align.word_spans(["▁", "2", "5", "▁birds"], "25 birds"), [0, 0, 0, 1])

    def test_apostrophes(self):
        self.assertEqual(align.word_spans(["▁don", "'", "t", "▁o", "'", "clock"], "don't o'clock"),
                         [0, 0, 0, 1, 1, 1])

    def test_any_whitespace_between_words(self):
        self.assertEqual(align.word_spans(["▁a", "▁b"], "  a \n b "), [0, 1])

    def test_a_mismatch_is_none(self):
        for pieces, text in (
            (["▁hello", "▁there"], "Hello there"),  # the tokenizer saw other letters
            (["▁Hello"], "Hello there"),  # a word with no piece
            (["▁Hello", "▁there", "."], "Hello there"),  # a piece with no word
            (["▁Hello", "▁the"], "Hello there"),  # a word cut short
            (["▁Hellothere"], "Hello there"),  # a piece across two words
            ([], "Hello"),
            ([], ""),
        ):
            self.assertIsNone(align.word_spans(pieces, text), (pieces, text))


if __name__ == "__main__":
    unittest.main()
