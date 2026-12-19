"""A body with no robot: the voice pipeline over WAV files instead of ``ReachyMini.media``.

    python -m reachy_sage_voice.local --in a.wav [b.wav] --out reply.wav

hears the files as one side of a conversation and writes what Sage says back. The settings are
the voice's own (README, "Settings"); the kernel token is this body's own device token.

``FileMedia`` is the microphone and the speaker the transport asks for (``transport.ReachyMedia``):
16 kHz WAV files heard at the pace a microphone delivers them, then silence, and whatever is
spoken written to one 24 kHz WAV (the TTS's rate) when playing stops.
"""

import argparse
import asyncio
import contextlib
import logging
import math
import os
import time
import wave
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

import numpy as np
import numpy.typing as npt
from sage_device.kernel import KernelClient, Session

from reachy_sage_voice.__main__ import load_settings
from reachy_sage_voice.pipeline import run
from reachy_sage_voice.transport import to_float32, to_pcm16

#: What this body declares to the kernel (protocol §2): it hears and speaks, and nothing else.
#: SAGE_VOICE_LOCAL_BODY replaces the description, for another body with the same parts.
MANIFEST = {
    "senses": ["speech"], "tools": [],
    "body": ("A Mac computer: its microphone and speaker, or the person's earbuds. "
             "No camera, no screen of your own, nothing that moves."),
    "output": {"medium": "speech"},
}

IN_RATE, OUT_RATE = 16000, 24000
#: The most one read returns: 20 ms, as the robot's microphone delivers.
CHUNK = IN_RATE // 50
#: Silence after each file, so one file is one turn.
#: ponytail: fixed; a reply longer than a file plus this is talked over by the next file.
GAP_S = 1.0


class FileMedia:
    """WAV files as the microphone, a WAV file as the speaker."""

    def __init__(self, sources: Iterable[str | Path], out: str | Path,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """Read every file in ``sources`` now; a file that is not 16 kHz 16-bit is refused."""
        clips = [np.zeros(0, dtype=np.float32)]
        for source in sources:
            with wave.open(str(source)) as w:
                if (w.getframerate(), w.getsampwidth()) != (IN_RATE, 2):
                    raise ValueError(f"{source}: the voice hears 16 kHz 16-bit WAV, this is "
                                     f"{w.getframerate()} Hz {8 * w.getsampwidth()}-bit")
                samples = to_float32(w.readframes(w.getnframes())).reshape(-1, w.getnchannels())
            clips += [samples.mean(axis=1, dtype=np.float32),
                      np.zeros(int(GAP_S * IN_RATE), dtype=np.float32)]
        self._audio, self._out, self._clock = np.concatenate(clips), Path(out), clock
        self.seconds = len(self._audio) / IN_RATE  # how long the files take to hear
        self._started, self._given = math.inf, 0
        self._played: list[npt.NDArray[np.float32]] = []

    def start_recording(self) -> None:
        """Start the clock the files are heard by."""
        self._started = self._clock()

    def stop_recording(self) -> None:
        """Nothing to release."""

    def get_audio_sample(self) -> npt.NDArray[np.float32] | None:
        """Return up to 20 ms of what a microphone would have by now, silence after the files."""
        count = min(CHUNK, int((self._clock() - self._started) * IN_RATE) - self._given)
        if count <= 0:
            return None
        chunk = self._audio[self._given:self._given + count]
        self._given += count
        return np.pad(chunk, (0, count - len(chunk)))

    def start_playing(self) -> None:
        """Nothing to open: the file is written when playing stops."""

    def push_audio_sample(self, data: npt.NDArray[np.float32]) -> None:
        """Keep what is spoken."""
        self._played.append(data)

    def stop_playing(self) -> None:
        """Write everything spoken so far as one WAV."""
        with wave.open(str(self._out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(OUT_RATE)
            w.writeframes(b"".join(to_pcm16(chunk) for chunk in self._played))

    def get_output_audio_samplerate(self) -> int:
        """Return the TTS's own rate, so nothing is resampled."""
        return OUT_RATE

    def play_sound(self, sound_file: str) -> None:
        """Play nothing: a robot's recorded sounds are not this body's."""


async def talk(media, env: Mapping[str, str] = os.environ) -> None:
    """Run the voice on ``media`` as this body, until cancelled."""
    client = KernelClient(env.get("SAGE_VOICE_KERNEL_URL", ""),
                          env.get("SAGE_VOICE_KERNEL_TOKEN", ""))
    session = Session(client, {**MANIFEST,
                               "body": env.get("SAGE_VOICE_LOCAL_BODY") or MANIFEST["body"]})
    await run(media, lambda name, sound: None, {}, env, session=session)


def main(argv: list[str] | None = None) -> None:
    """Hear the WAV files, write the reply, and stop."""
    parser = argparse.ArgumentParser(prog="python -m reachy_sage_voice.local", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="sources", nargs="+", required=True, metavar="WAV",
                        help="what the body hears: 16 kHz 16-bit WAV files, one turn each")
    parser.add_argument("--out", required=True, metavar="WAV", help="what Sage says, 24 kHz")
    # ponytail: a fixed wait, not "the reply has ended"; raise it for a slow model or a long answer.
    parser.add_argument("--wait", type=float, default=15.0, metavar="S",
                        help="seconds to go on after the last file, for the reply (default 15)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    load_settings()
    media = FileMedia(args.sources, args.out)
    with contextlib.suppress(TimeoutError):  # heard, answered, and the reply is written
        asyncio.run(asyncio.wait_for(talk(media), media.seconds + args.wait))


if __name__ == "__main__":
    main()
