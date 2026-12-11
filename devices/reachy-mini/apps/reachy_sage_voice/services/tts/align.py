"""When each word of a sentence is said, from the speech model's attention to its text. No model.

For every audio frame the caller gives one score per word (the attention of that frame to the
word's text tokens) and whether the frame is voiced; the words are walked in order, one frame at a
time, with no lookahead. Nothing uses this yet: app.py still guesses (words_spoken).

The method is pocket-tts-timestamped's (MIT): https://github.com/dpm63/pocket-tts-timestamped
"""
import numpy as np

FRAME_S = 0.08  # Pocket's audio frames come at 12.5 Hz
# Under this the attention has left the current word, so a later word than the next may open.
GONE = 0.001
# The two heads whose attention follows the text most steadily, (layer, head) from 0: measured for
# azelma, the two most diagonal of 96 (bench/LEDGER.md, "Voice word timings").
HEADS = ((3, 8), (2, 0))


def word_spans(pieces, text):
    """For each tokenizer piece, the index of the word of text.split() it is part of.

    None when the pieces do not spell the words (the tokenizer saw another text, or a piece
    crosses two words): the caller then falls back to the guess. A piece that is only the word
    mark stays with the word before it, where its score does no harm.
    """
    words = text.split()
    spans, word, left = [], 0, words[0] if words else ""
    for piece in pieces:
        piece = piece.replace("▁", "").strip()
        if piece and not left and word + 1 < len(words):
            word += 1
            left = words[word]
        if not left.startswith(piece):
            return None
        left = left[len(piece):]
        spans.append(word)
    return spans if spans and not left and word == len(words) - 1 else None


class Aligner:
    """The start and the end of each of n words, as ("start" | "end", word, seconds) events.

    The first word opens on the first voiced frame. The next opens, and the current one closes,
    on a frame that scores it higher. A word the attention passed over opens and closes with the
    one after it, and those the audio never reached at its end: every word comes back once.
    """

    def __init__(self, n):
        """Start before the first of n words."""
        self.n, self.word, self.frame = n, -1, 0

    def feed(self, scores, voiced):
        """Return the events of the next frame: scores is one number per word."""
        seconds = self.frame * FRAME_S
        self.frame += 1
        to = self.word
        if to < 0:
            to = 0 if voiced and self.n else -1
        elif to + 1 < self.n:
            later = scores[to + 1:]
            if later[0] > scores[to]:
                to += 1
            elif scores[to] < GONE and later.max() > scores[to]:
                to += 1 + int(np.argmax(later))
        return self._open(to, seconds)

    def finish(self, seconds):
        """Return the events that are left when the audio ends, seconds long."""
        return [*self._open(self.n - 1, seconds), ("end", self.n - 1, seconds)][:2 * self.n]

    def _open(self, to, seconds):
        events = []
        for word in range(self.word + 1, to + 1):
            events += [("end", word - 1, seconds), ("start", word, seconds)][not word:]
        self.word = to
        return events


def stamps(words, events, offset):
    """[{word, start_time, end_time}] as words_spoken gives them, from all an Aligner's events."""
    at = {(kind, word): seconds for kind, word, seconds in events}
    return [{"word": w, "start_time": round(offset + at["start", i], 3),
             "end_time": round(offset + at["end", i], 3)} for i, w in enumerate(words)]
