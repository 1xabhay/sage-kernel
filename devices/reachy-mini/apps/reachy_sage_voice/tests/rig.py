"""Fake speech services: a scripted HTTP server (conftest ``http_server``) made a TTS or an STT."""

import base64
import json

import numpy as np

from reachy_sage_voice.tts import RATE

WORD_S = 0.1  # how long the fake TTS takes to say each word
FRAME_S = 0.08  # Pocket's frame: the live server sends one line for each


def _captioned(fake):
    """Answer as the live TTS streams captioned speech (services/tts/app.py).

    One NDJSON line per audio frame, the words on the first line and none after. Every word is
    WORD_S long.
    """
    text = fake.requests[-1]["body"]["input"]
    said = text.split()
    audio = np.ones(int(RATE * WORD_S * len(said)), dtype=np.int16) * 1000
    stamps = [{"word": w, "start_time": i * WORD_S, "end_time": (i + 1) * WORD_S}
              for i, w in enumerate(said)]
    size = int(RATE * FRAME_S)
    lines = [{"audio": base64.b64encode(audio[at:at + size].tobytes()).decode(),
              "audio_format": "audio/pcm", "timestamps": [] if at else stamps}
             for at in range(0, len(audio), size)]
    return 200, "".join(json.dumps(line) + "\n" for line in lines).encode()


def speaks(server) -> None:
    """Make ``server`` the fake TTS."""
    server.script("POST", "/dev/captioned_speech", _captioned)


def transcribes(server, text: str) -> None:
    """Make ``server`` an STT that hears ``text`` in whatever audio it is sent."""
    server.script("POST", "/v1/audio/transcriptions", (200, {"text": text}))
