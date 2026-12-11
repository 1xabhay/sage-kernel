"""Word timings read from Pocket TTS's own attention: how right they are, measured.

A forward hook on the rotary embedding every layer of Pocket's language model shares sees each
layer's keys when the text is prompted and its query at every audio frame: their softmax over the
text tokens is what the frame attends to. services/tts/align.py walks the words on those scores.
The reference is this project's speech to text (Parakeet's token times, 80 ms apart) on the same
audio; today's guess (services/tts/app.py, the letters' share of a guessed length) is beside it.

Loads both speech models natively, so never beside the live companion. Only invented lines; the
audio stays in memory. Results go in sage-kernel bench/LEDGER.md, "Voice word timings".

    cd services && uv run python ../bench/tts_align.py            # CACHE=<dir> keeps the sayings
"""
import difflib
import importlib.util
import itertools
import os
import pickle
import re
import sys
import time
from pathlib import Path

import numpy as np
import torch

SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES / "tts"))
import align  # noqa: E402

SENTENCES = [
    "I watched the rain on the window this morning.", "It was lovely.", "Hello there.",
    "How are you today?", "Good morning!", "I was watching the light on your desk.", "Yes.",
    "That sounds like a long day, do you want to tell me about it?",
    "I think the kettle has just finished boiling.",
    "There were 25 birds on the fence at seven o'clock.", "Okay, I will be quiet now.",
    "I don't know that one, but I would like to hear more about how it went yesterday.",
]
MORE = [
    "Maya and Oliver left at 7:30 this morning.", "It is 25 degrees outside, so take a hat.",
    "I can't find it, but we'll look again tomorrow.", "Sure.",
    "Professor Nakamura said the train to Edinburgh leaves at 9:15.",
    "She's sure they've got 3 apples and 12 pears.",
    "When the afternoon gets quiet I like to listen to the wind in the trees and think about all "
    "the small things that happened today.",
    "Thanks, Priya.", "It's 2026, isn't it?",
    "Wait, didn't Tomasz call you at 6:45 about the 30 chairs?",
]
NAMES = {"maya", "oliver", "nakamura", "edinburgh", "priya", "tomasz"}
SAYINGS = [(s, t) for t in range(3) for s in SENTENCES] + [(s, t) for t in range(2) for s in MORE]
FRAME = 1920  # samples: 80 ms at 24 kHz
VOICED_RMS = 0.01
THEIRS = ((3, 8), (2, 0))  # pocket-tts-timestamped's heads for English, (layer, head) from 0


class Tap:
    """Per prompted text, its token ids and each frame's attention to them, all layers and heads.

    The conditioner runs once per model step: with the text's ids when it is prompted, with none
    at an audio frame. The rotary embedding then runs once per layer, on that step's new queries
    and keys alone, so the keys of the prompt step are exactly the text's (the voice's are
    already in the cache and never pass here).
    """

    def __init__(self, model):
        """Register the two hooks; close() removes them."""
        lm = model.flow_lm
        self.parts, self.keys, self.prompt, self.at = [], [], False, []
        self.hooks = [lm.conditioner.register_forward_hook(self._text),
                      lm.transformer.rope.register_forward_hook(self._rope)]

    def _text(self, _module, args, _out):
        ids = args[0][0].tolist()
        self.prompt = bool(ids)
        if ids:
            self.parts.append((ids, []))
            self.keys = []
        elif self.parts:
            self.parts[-1][1].append([])
            self.at.append(time.monotonic())

    def _rope(self, _module, _args, out):
        q, k = out  # (1, steps, heads, 64) each, after the rotation
        if self.prompt:
            self.keys.append(k[0])
        elif self.parts and q.shape[1] == 1:
            row = self.parts[-1][1][-1]
            scores = torch.einsum("hd,thd->ht", q[0, 0], self.keys[len(row)]) / q.shape[-1] ** 0.5
            row.append(scores.softmax(-1))

    def close(self):
        """Unhook, and return [(ids, scores[frame, layer, head, token])] and each row's time."""
        for hook in self.hooks:
            hook.remove()
        return [(ids, torch.stack([torch.stack(r) for r in rows]).numpy())
                for ids, rows in self.parts], self.at


def say(model, state, text, tap=True, seed=None):
    """One saying: its audio, how its chunks came, and what the tap saw."""
    if seed is not None:
        torch.manual_seed(seed)
    tap = Tap(model) if tap else None
    start, chunks, at = time.monotonic(), [], []
    for chunk in model.generate_audio_stream(state, text):
        chunks.append(chunk.numpy())
        at.append(time.monotonic())
    parts, rows_at = tap.close() if tap else ([], [])
    return {"text": text, "audio": np.concatenate(chunks), "chunks": [len(c) for c in chunks],
            "chunks_at": [t - start for t in at], "rows_at": [t - start for t in rows_at],
            "parts": parts}


def heard(stt, audio):
    """[(word, start seconds)] as the speech to text hears 24 kHz audio."""
    audio = np.interp(np.arange(0, len(audio), 1.5), np.arange(len(audio)), audio)
    result = stt.with_timestamps().recognize(audio.astype("float32"), sample_rate=16000)
    words = []
    for token, at in zip(result.tokens or [], result.timestamps or [], strict=False):
        if token.startswith(" ") or not words:
            words.append([token.strip(), at])
        else:
            words[-1][0] += token
    return [(w, float(at)) for w, at in words if w]


def plain(word):
    """Return the word as compared: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", word.lower())


def reference(words, heard_words):
    """Each word's heard start, or None when the transcript is not the same words.

    A written number may be heard as several words ("25" as "twenty five"): it takes the first
    one's start. Any other difference drops the saying.
    """
    a, b = [plain(w) for w in words], [plain(w) for w, _ in heard_words]
    starts = [None] * len(a)
    for op, i, j, k, _ in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            starts[i:j] = [at for _, at in heard_words[k:k + j - i]]
        elif op == "replace" and j - i == 1 and any(c.isdigit() for c in a[i]):
            starts[i] = heard_words[k][1]
        else:
            return None
    return starts


def word_scores(saying, tokenizer):
    """Per prompted part: (its words, scores[frame, layer, head, word]), or None if unmapped.

    Pocket says the text it prepared (first letter capital, an end mark added, quotes replaced),
    so the words are those of the decoded ids. The last row of a part has no audio: dropped.
    """
    out = []
    for ids, scores in saying["parts"]:
        words = tokenizer.decode(ids).split()
        spans = align.word_spans([tokenizer.id_to_token(i) for i in ids], " ".join(words))
        if spans is None:
            return None
        by_word = np.zeros((*scores.shape[:3], len(words)), dtype=scores.dtype)
        np.add.at(by_word, (..., spans), scores)
        out.append((words, by_word[:-1]))
    return out


def voiced(audio):
    """Per 80 ms frame, whether it is louder than silence."""
    frames = audio[:len(audio) // FRAME * FRAME].reshape(-1, FRAME)
    return np.sqrt((frames ** 2).mean(axis=1)) > VOICED_RMS


class First(align.Aligner):
    """Doubt (a): past a word the attention left, open the first later word, not the best."""

    def feed(self, scores, voiced):
        """As Aligner.feed, with the other escape."""
        to = self.word
        if 0 <= to < self.n - 1 and scores[to] < align.GONE and scores[to + 1] <= scores[to]:
            later = scores[to + 1:] > scores[to]
            if later.any():
                seconds = self.frame * align.FRAME_S
                self.frame += 1
                return self._open(to + 1 + int(np.argmax(later)), seconds)
        return super().feed(scores, voiced)


class VoicedOnly(align.Aligner):
    """Doubt (b): no word opens on an unvoiced frame."""

    def feed(self, scores, voiced):
        """As Aligner.feed, holding the current word through silence."""
        held = voiced or self.word < 0
        return super().feed(scores if held else np.eye(self.n)[self.word], voiced)


def starts(saying, parts, heads, aligner=align.Aligner):
    """Every word's (start, end) by the aligner on the mean of the heads' scores."""
    layers, hs = zip(*heads, strict=True)
    loud, out, frame = voiced(saying["audio"]), [], 0
    for words, scores in parts:
        walker, events = aligner(len(words)), []
        for row, v in zip(scores[:, layers, hs].mean(axis=1), loud[frame:], strict=False):
            events += walker.feed(row, v)
        events += walker.finish(len(scores) * align.FRAME_S)
        out += [(w["start_time"], w["end_time"])
                for w in align.stamps(words, events, frame * align.FRAME_S)]
        frame += len(scores)
    return out


def errors(sayings, guess):
    """Signed start errors in ms against the reference, with each word, over the sayings."""
    return [(1000 * (got - ref), word) for s in sayings
            for (got, _), ref, word in zip(guess(s), s["ref"], s["text"].split(), strict=True)
            if ref is not None]


def row(name, errs):
    """One line of the accuracy table."""
    if not errs:
        return f"| {name} | 0 | | | | | |"
    e = np.abs([e for e, _ in errs])
    return (f"| {name} | {len(e)} | {np.median(e):.0f} | {np.percentile(e, 90):.0f} "
            f"| {100 * (e <= 80).mean():.0f} | {100 * (e <= 160).mean():.0f} "
            f"| {np.median([x for x, _ in errs]):+.0f} |")


def table(name, errs):
    """Return the line for all words, then those for numbers and names."""
    return [row(name, errs), row(name + ", numbers", [x for x in errs if re.search(r"\d", x[1])]),
            row(name + ", names", [x for x in errs if plain(x[1]) in NAMES])]


def diagonality(parts, loud):
    """Per head: the share of voiced frames whose best word does not go back; its correlation."""
    (_, scores), = parts
    best = scores.argmax(axis=-1)[loud[:len(scores)]]  # (frame, layer, head)
    if len(best) < 3 or scores.shape[-1] < 2:
        return None
    steady = (np.diff(best, axis=0) >= 0).mean(axis=0)
    frames = np.arange(len(best))
    corr = np.array([[np.corrcoef(frames, best[:, layer, h])[0, 1] if best[:, layer, h].std() else 0
                      for h in range(best.shape[2])] for layer in range(best.shape[1])])
    return steady, corr


def heat(saying, parts, heads):
    """Words down, frames across: the heads' mean score as a character ramp."""
    layers, hs = zip(*heads, strict=True)
    (words, scores), = parts
    ramp, mean = " .:-=+*#%@", scores[:, layers, hs].mean(axis=1)
    loud = "".join("^" if v else " " for v in voiced(saying["audio"]))
    lines = [f"{w[:10]:>10} |" + "".join(ramp[min(9, int(v * 10))] for v in mean[:, i]) + "|"
             for i, w in enumerate(words)]
    return "\n".join([*lines, f"{'voiced':>10} |{loud[:len(mean)]}|"])


def collect(model, state, stt):
    """Every saying, tapped and transcribed, and the hook's cost on the 12 sentences."""
    sayings = []
    for text, take in SAYINGS:
        s = say(model, state, text)
        s["take"], s["heard"] = take, heard(stt, s["audio"])
        sayings.append(s)
        print(f"said {len(sayings)}/{len(SAYINGS)}", file=sys.stderr)
    cost = {tap: [say(model, state, t, tap=tap, seed=i) for _ in range(2)
                  for i, t in enumerate(SENTENCES)] for tap in (False, True)}
    for runs in cost.values():
        for r in runs:
            del r["parts"], r["audio"]
    return sayings, cost


def main():
    """Say, tap, transcribe, and print the results as the ledger has them."""
    import app as tts

    cache = Path(os.environ["CACHE"]) / "tts_align.pkl" if os.environ.get("CACHE") else None
    model = tts.load()
    tokenizer = model.flow_lm.conditioner.tokenizer.tokenizer
    if cache and cache.exists():
        sayings, cost = pickle.loads(cache.read_bytes())  # our own file, written below
    else:
        spec = importlib.util.spec_from_file_location("stt_app", SERVICES / "stt" / "app.py")
        stt = importlib.util.module_from_spec(spec)  # the other service's app.py
        spec.loader.exec_module(stt)
        state = model.get_state_for_audio_prompt(tts.VOICE)
        model.generate_audio(state, "Ready.")
        sayings, cost = collect(model, state, stt.load())
        if cache:
            cache.write_bytes(pickle.dumps((sayings, cost)))

    print("## 1. Hook")
    for label, runs in cost.items():
        frames = sum(sum(r["chunks"]) for r in runs) / FRAME
        print(f"tap {label}: {len(runs)} sayings, {frames:.0f} frames, "
              f"{1000 * sum(r['chunks_at'][-1] for r in runs) / frames:.1f} ms a frame, first "
              f"audio median {1000 * np.median([r['chunks_at'][0] for r in runs]):.0f} ms")
    same = all(a["chunks"] == b["chunks"] or sum(a["chunks"]) == sum(b["chunks"])
               for a, b in zip(*cost.values(), strict=True))
    print(f"same seed gives the same length with and without the tap: {same}")
    sizes = [c // FRAME for s in sayings for c in s["chunks"]]
    surplus = [sum(len(sc) for _, sc in s["parts"]) - len(s["audio"]) // FRAME for s in sayings]
    late = sum(r > c for s in sayings for r, c in zip(
        s["rows_at"], np.repeat(s["chunks_at"], np.array(s["chunks"]) // FRAME), strict=False))
    print(f"frames in a chunk: {np.bincount(sizes).tolist()} (count by size from 0); every chunk "
          f"whole frames: {all(c % FRAME == 0 for s in sayings for c in s['chunks'])}")
    print(f"score rows beyond the audio's frames, per saying: {sorted(set(surplus))}; prompts per "
          f"saying: {sorted({len(s['parts']) for s in sayings})}; rows computed after their "
          f"frame's chunk came out: {late}")
    for s in sayings:
        s["words"] = word_scores(s, tokenizer)
        if s["take"] == 0:
            pieces = [[tokenizer.id_to_token(i) for i in ids] for ids, _ in s["parts"]]
            print(f"  {s['text']!r} -> {pieces} mapped: {s['words'] is not None}")
    mapped = [s for s in sayings if s["words"] is not None
              and sum(len(w) for w, _ in s["words"]) == len(s["text"].split())]
    print(f"word_spans maps {len(mapped)} of {len(sayings)} sayings")

    print("\n## 3. Reference")
    for s in mapped:
        s["ref"] = reference(s["text"].split(), s["heard"])
        if s["ref"] is None:
            print(f"  skipped: {s['text']!r} heard as {' '.join(w for w, _ in s['heard'])!r}")
    timed = [s for s in mapped if s["ref"] is not None]
    print(f"{len(timed)} of {len(mapped)} sayings transcribe to the same words")

    print("\n## 2. Heads")
    one = [s for s in timed if s["take"] == 0 and len(s["parts"]) == 1]
    scored = [d for s in one if (d := diagonality(s["words"], voiced(s["audio"])))]
    steady, corr = (np.mean([d[i] for d in scored], axis=0) for i in (0, 1))
    grid = [(layer, h) for layer in range(steady.shape[0]) for h in range(steady.shape[1])]
    err = {head: np.median(np.abs([e for e, _ in errors(one, lambda s, h=head: starts(
        s, s["words"], (h,)))])) for head in grid}
    ranked = sorted(grid, key=lambda g: -corr[g] * steady[g])
    best = tuple(ranked[:2])
    print(f"over {len(scored)} first takes; head: steady share, correlation, median start error ms")
    for head in ranked[:8]:
        print(f"  L{head[0]}H{head[1]}: {steady[head]:.2f}, {corr[head]:.2f}, {err[head]:.0f}")
    print(f"the two most diagonal are theirs (L3H8+L2H0): {set(best) == set(THEIRS)}")
    for s in (one[2], one[7]):
        print(f"\n{s['text']}\n{heat(s, s['words'], best)}")

    print("\n## 4. Accuracy (word starts against the reference)")
    print("| words' starts by | words | median ms | p90 ms | within 80 ms % | within 160 ms % "
          "| median signed ms |\n|---|---|---|---|---|---|---|")

    def guess(s, known=False):
        seconds = len(s["audio"]) / 24000 if known else \
            tts.PAUSE_S + len("".join(s["text"].split())) / tts.LETTERS_PER_S
        return [(w["start_time"], w["end_time"]) for w in tts.words_spoken(s["text"], seconds, 0.0)]

    def attention(s, walker=align.Aligner):
        return starts(s, s["words"], best, walker)

    def split(fn):  # signed errors of the first words, and of the others
        each = [[1000 * (g[0] - r) for g, r in zip(fn(s), s["ref"], strict=True)] for s in timed]
        return [(e[0], "") for e in each], [(x, "") for e in each for x in e[1:]]

    print("\n".join(table("attention", errors(timed, attention))))
    for name, errs in zip(("attention, first words", "attention, other words"), split(attention),
                          strict=True):
        print(row(name, errs))
    print("\n".join(table("today's guess (streamed)", errors(timed, guess))))
    print(row("today's guess, other words", split(guess)[1]))
    print(row("letters over the real length", errors(timed, lambda s: guess(s, known=True))))
    spans = [attention(s) for s in timed]
    ends = sum(abs(sp[-1][1] - len(s["audio"]) / 24000) < 0.001
               for sp, s in zip(spans, timed, strict=True))
    back = sum(b[0] < a[0] for sp in spans for a, b in itertools.pairwise(sp))
    after = np.bincount([np.argmax(voiced(s["audio"])[::-1]) for s in timed]).tolist()
    print(f"starts go backwards: {back}; zero-length words: "
          f"{sum(a == b for sp in spans for a, b in sp)} of {sum(map(len, spans))}; last word ends "
          f"with the audio: {ends} of {len(timed)}; frames after the last voiced one: {after}")
    # The reference itself, against the first 10 ms louder than silence: first words only.
    onset = [np.argmax(np.sqrt((s["audio"][:len(s["audio"]) // 240 * 240].reshape(-1, 240) ** 2)
                               .mean(axis=1)) > VOICED_RMS / 2) * 0.01 for s in timed]
    for name, firsts in (("reference", [s["ref"][0] for s in timed]),
                         ("attention", [sp[0][0] for sp in spans])):
        d = 1000 * (np.array(firsts) - onset)
        print(f"first word by the {name} minus the audio's onset: median {np.median(d):+.0f} ms, "
              f"p10 {np.percentile(d, 10):+.0f}, p90 {np.percentile(d, 90):+.0f}")

    print("\n## 5. Doubts")
    for name, walker in (("first later word", First), ("no word opens unvoiced", VoicedOnly)):
        print(row(name, errors(timed, lambda s, w=walker: attention(s, w))))
    for gone in (0, 0.01, 0.05):
        align.GONE, was = gone, align.GONE
        print(row(f"GONE = {gone}", errors(timed, attention)))
        align.GONE = was
    print(row("other words, half a frame later",
              [(e + 1000 * align.FRAME_S / 2, w) for e, w in split(attention)[1]]))
    current, jumps = [], 0
    for s in timed:
        for words, scores in s["words"]:
            walker = align.Aligner(len(words))
            for r, v in zip(scores[:, *zip(*best, strict=True)].mean(axis=1), voiced(s["audio"]),
                            strict=False):
                before = walker.word
                walker.feed(r, v)
                jumps += before >= 0 and walker.word > before + 1
                current += [r[walker.word]] * (walker.word >= 0)
    loud = [voiced(s["audio"]) for s in timed]
    quiet = sum(not v[min(round(a / align.FRAME_S), len(v) - 1)]
                for sp, v in zip(spans, loud, strict=True) for a, _ in sp[1:])
    print(f"jumps past a word: {jumps}; the current word's score: lowest {min(current):.3f}, "
          f"1st percentile {np.percentile(current, 1):.2f}, median {np.median(current):.2f}; words "
          f"(not the first) that open on an unvoiced frame: {quiet}; unvoiced frames before the "
          f"first "
          f"voiced: {np.bincount([int(np.argmax(v)) for v in loud]).tolist()}")


if __name__ == "__main__":
    main()
