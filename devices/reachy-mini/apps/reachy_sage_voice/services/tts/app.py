"""Text to speech: Kyutai's Pocket TTS (100M, PyTorch, CPU) behind OpenAI's speech endpoint.

Pipecat's OpenAITTSService posts JSON to POST /v1/audio/speech with `input`, `model`, `voice`,
`response_format: "pcm"` and optionally `speed` and `instructions`, then reads the body as a
stream of raw 16-bit little-endian mono PCM at 24 kHz. Here the body streams each 80 ms frame as
Pocket decodes it, so the first audio plays while the rest is synthesised.

POST /dev/captioned_speech (Kokoro-FastAPI's path and shape) adds when each word is spoken, so
an interrupted voice knows what was heard. Streamed, it also comes frame by frame, and each word
goes out with the frame it starts in: Pocket's attention to its text says which (Tap, align.py).
A sentence that cannot be timed so, and the reply that is not streamed, share the sentence's audio
among its words by their length (words_spoken).

The voice is azelma (VCTK p303, CC BY 4.0) at temperature 0.6: the owner's choice, 2026-10-23.
"""
import base64
import collections
import functools
import json
import logging
import os
import re
import threading
from contextlib import asynccontextmanager

import align
import anyio
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

RATE = 24000
FRAME = 1920  # samples in one of Pocket's 80 ms frames
VOICED_RMS = 0.01  # a frame louder than this is speech: the first word opens on the first one
VOICE = "azelma"
TEMPERATURE = 0.6  # Kyutai's evals preferred 0.3; the owner chose 0.6
# How long azelma takes over a sentence, measured: about 0.9 s of pauses plus 21 letters a second.
PAUSE_S, LETTERS_PER_S = 0.9, 21
# Only azelma: Kyutai's card gives its source and licence. cosette (Expresso) and jean (EARS) are
# non-commercial; the rest are unverified. Check tts-voices' card before adding one.
VOICES = (VOICE,)
log = logging.getLogger("tts")
logging.basicConfig(format="%(name)s: %(message)s")
_model = None
_tap = None
# The tap is on the one shared model, so one generation at a time, captioned or plain.
_generating = threading.Lock()
# ponytail: how long a reply waits for the one before it to end, a guess: a reply's making takes
# about a quarter of its playing, so a wait this long means the lock leaked, not a long reply.
BUSY_S = 30


class Stream(StreamingResponse):
    """A streamed reply whose generator is closed as the response ends, however it ends.

    Starlette leaves the generator of a listener that hung up to the garbage collector, which in a
    quiet process comes hours later: on 2026-12-14 the generation's lock stayed held that long.
    """

    def __init__(self, parts, media_type):
        """Keep the generator, to close it."""
        super().__init__(parts, media_type=media_type)
        self.parts = parts

    async def __call__(self, scope, receive, send):
        """Send the reply, then close its generator: the lock it holds is free again."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):  # a hung-up listener cancels this task
                await run_in_threadpool(self.parts.close)


class Tap:
    """Each audio frame's attention to the text's tokens: the mean of align.HEADS, one row a frame.

    Pocket's conditioner runs once per model step: with the text's ids when it is prompted, with
    none at an audio frame. The rotary embedding every layer shares then runs once per layer, on
    that step's new queries and keys alone, so the keys of the prompt step are exactly the
    text's. A row is whole before its frame's audio comes out, and one more follows the last
    frame (the step that stops makes no audio). Measured: bench/LEDGER.md, "Voice word timings".
    """

    def __init__(self, model):
        """Register the two hooks, for as long as the model lives."""
        self.keys, self.prompt, self.layer, self.heads = [], False, 0, []
        self.start()
        model.flow_lm.conditioner.register_forward_hook(self._text)
        model.flow_lm.transformer.rope.register_forward_hook(self._rope)

    def start(self):
        """Forget the generation before: prompts is each prompted text's ids, rows the frames'."""
        self.prompts, self.rows = [], collections.deque()

    def _text(self, _module, args, _out):
        ids = args[0][0].tolist()
        self.prompt, self.layer, self.heads = bool(ids), 0, []
        if ids:
            self.prompts.append(ids)
            self.keys = []

    def _rope(self, _module, _args, out):
        q, k = (np.asarray(x)[0] for x in out)  # (steps, heads, 64) each, after the rotation
        layer, self.layer = self.layer, self.layer + 1
        if self.prompt:
            self.keys.append(k)
        elif len(q) == 1 and layer < len(self.keys):
            for head in (h for at, h in align.HEADS if at == layer):
                scores = self.keys[layer][:, head] @ q[0, head] / q.shape[-1] ** 0.5
                scores = np.exp(scores - scores.max())
                self.heads.append(scores / scores.sum())
                if len(self.heads) == len(align.HEADS):
                    self.rows.append(np.mean(self.heads, axis=0))


def fetch():
    """Download the weights and the voices into the Hugging Face cache."""
    model = load()
    for v in VOICES:
        model.get_state_for_audio_prompt(v)


def load():
    """Load Pocket's English model at the owner's temperature, tapped."""
    global _tap
    from pocket_tts import TTSModel

    # int8 halves the time in the Colima image (real-time factor 0.68 to 0.47); natively, no gain.
    model = TTSModel.load_model(temp=TEMPERATURE, quantize=True)
    _tap = Tap(model)
    return model


@functools.cache
def state(voice):
    """Return the voice's prompt state, read once from the baked cache; each generation copies it."""
    return _model.get_state_for_audio_prompt(voice)


@asynccontextmanager
async def lifespan(_app):
    global _model
    _model = load()
    _model.generate_audio(state(VOICE), "Ready.")  # the first call pays for setup, not a user
    yield


app = FastAPI(lifespan=lifespan)


class Speech(BaseModel):  # OpenAI's fields
    input: str
    voice: str = VOICE
    model: str = "pocket"  # one model; accepted and ignored
    response_format: str = "pcm"
    # ponytail: Pocket has no speed control, so the voice styles' 0.9-1.1 are ignored; time-stretch
    # the audio (pitch-preserving) if the owner misses them.
    speed: float = 1.0
    instructions: str | None = None  # OpenAI's acting notes; Pocket has none, ignored


class CaptionedSpeech(Speech):
    stream: bool = True  # one JSON line per sentence; false: one object for the whole reply


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


@app.get("/health")
def health():
    return {"ready": _model is not None}


@app.get("/v1/audio/voices")
def voices():
    return {"voices": list(VOICES)}


def validated(req: Speech) -> list[str]:
    if req.response_format != "pcm":
        raise HTTPException(400, "only response_format 'pcm' (16-bit mono 24 kHz) is supported")
    if req.voice not in VOICES:
        raise HTTPException(400, f"unknown voice {req.voice!r}; GET /v1/audio/voices lists them")
    if not 0.5 <= req.speed <= 2.0:
        raise HTTPException(400, "speed must be between 0.5 and 2.0")
    parts = sentences(req.input)
    if not parts:
        raise HTTPException(400, "input is empty")
    return parts


def pcm16(audio):
    return (np.clip(audio.numpy(), -1, 1) * 32767).astype("<i2").tobytes()


def frames(text, voice):
    """Pocket's audio frames for the text; a closed stream (the listener cut in) stops generating.

    One generation at a time.
    ponytail: a second request waits for the first to end (Pocket ran them side by side, each
    slower). A lock per tap, and a model per lock, if two voices ever speak at once.
    """
    stop = threading.Event()
    if not _generating.acquire(timeout=BUSY_S):
        log.error("busy: the reply before did not end in %s s, so this one is not said", BUSY_S)
        raise RuntimeError("the reply before did not end")
    try:
        _tap.start()
        stream = _model.generate_audio_stream(state(voice), text, stop=stop)
        try:
            # Not yield from: a close must leave the stream open to drain.
            for frame in stream:  # noqa: UP028
                yield frame
        finally:
            stop.set()
            for _ in stream:  # Pocket's own threads end here, before the next generation's rows
                pass
    finally:
        _generating.release()


def token_words(words):
    """For each token Pocket was prompted with, the index of the word it is part of.

    Pocket says the text it prepared (first letter capital, an end mark added), so the tokens are
    matched to their own decoded text and only the number of words to the sentence's.
    """
    tokenizer = _model.flow_lm.conditioner.tokenizer.tokenizer
    ids = _tap.prompts[0]
    said = tokenizer.decode(ids)
    spans = align.word_spans([tokenizer.id_to_token(i) for i in ids], said)
    if spans is None:
        raise ValueError("the tokens do not spell the words")
    if len(said.split()) != len(words):
        raise ValueError("another number of words was prompted")
    return spans


def frame_scores(audio, spans):
    """For each 80 ms frame of a chunk: its score for every word, and whether it is voiced."""
    if len(_tap.prompts) != 1:  # over about 50 tokens Pocket splits a text and prompts each part
        raise ValueError(f"{len(_tap.prompts)} prompts")
    if len(audio) % FRAME:
        raise ValueError("a chunk is not whole frames")
    if len(_tap.rows) < len(audio) // FRAME:
        raise ValueError("the score rows ran out")
    return [(np.bincount(spans, _tap.rows.popleft()), np.sqrt((frame ** 2).mean()) > VOICED_RMS)
            for frame in audio.reshape(-1, FRAME)]


def words_spoken(sentence, seconds, offset):
    """[{word, start_time, end_time}] for each word of the sentence as written.

    ponytail: the guess, for what the attention cannot time (streamed's fallback) and the reply
    that is not streamed: each word gets a share of the sentence's audio by its length, trailing
    pause included, so a long word or a number ("25") said faster or slower than its letters is
    misplaced by up to a word or two. The aligner's own ends for the unstreamed reply if anything
    comes to read them."""
    words = sentence.split()
    ends = np.cumsum([len(w) for w in words]) / sum(len(w) for w in words) * seconds
    starts = np.concatenate([[0.0], ends[:-1]])
    return [{"word": w, "start_time": round(offset + s, 3), "end_time": round(offset + e, 3)}
            for w, s, e in zip(words, starts, ends, strict=True)]


@app.post("/v1/audio/speech")
def speech(req: Speech):
    validated(req)
    return Stream((pcm16(f) for f in frames(req.input, req.voice)), media_type="audio/pcm")


@app.post("/dev/captioned_speech")
def captioned_speech(req: CaptionedSpeech):
    parts = validated(req)

    def whole(part, offset):  # the sentence, then its words over its real length
        audio = b"".join(pcm16(f) for f in frames(part, req.voice))
        yield audio, words_spoken(part, len(audio) / 2 / RATE, offset)

    def streamed(part, offset):
        # Each word goes out with the chunk it starts in, where Pocket's attention opens it
        # (align.py); its end is not known yet, so the chunk's end stands for it. A sentence
        # that cannot be aligned says why, once, and the words not yet sent go out by the letters'
        # guess as before, none earlier than the chunk they go with.
        # ponytail: a chunk waits for the next one, so that the words the audio never reached
        # (none in 376 measured) go out with the last: one frame's making (about 20 ms) later
        # for the first audio. Send them on a line with no audio instead, once the voice is
        # shown to take one.
        words, spans, held, end, sent = part.split(), None, None, offset, 0
        walker = align.Aligner(len(words))
        guess = PAUSE_S + len("".join(words)) / LETTERS_PER_S

        def stamps(events):
            return [{"word": words[w], "start_time": round(offset + s, 3),
                     "end_time": round(end, 3)} for kind, w, s in events if kind == "start"]

        for f in frames(part, req.voice):
            audio, at, now = f.numpy(), round(end, 3), []
            end += len(audio) / RATE
            if walker:
                try:
                    spans = spans or token_words(words)
                    now = stamps([e for scores, voiced in frame_scores(audio, spans)
                                  for e in walker.feed(scores, voiced)])
                    sent += len(now)
                except ValueError as why:  # numpy's too, of a row that does not fit the tokens
                    log.warning("word timings: a sentence by the letters' guess (%s)", why)
                    walker = None
                    now = [{"word": w["word"], "start_time": max(w["start_time"], at),
                            "end_time": max(w["end_time"], at)}
                           for w in words_spoken(part, guess, offset)[sent:]]
            if held:
                yield held
            held = pcm16(f), now
        if held:
            yield held[0], held[1] + (stamps(walker.finish(end - offset)) if walker else [])

    def chunks(each):
        offset = 0.0
        for part in parts:
            for audio, stamps in each(part, offset):
                yield audio, stamps
                offset += len(audio) / 2 / RATE

    def line(audio, stamps):
        return json.dumps({"audio": base64.b64encode(audio).decode(), "audio_format": "audio/pcm",
                           "timestamps": stamps}) + "\n"

    if req.stream:
        return Stream((line(a, t) for a, t in chunks(streamed)), media_type="application/x-ndjson")
    done = list(chunks(whole))
    return Response(line(b"".join(a for a, _ in done), [w for _, t in done for w in t]), media_type="application/json")


if __name__ == "__main__":
    import sys

    import uvicorn

    if sys.argv[1:] == ["fetch"]:
        fetch()
    else:
        uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
