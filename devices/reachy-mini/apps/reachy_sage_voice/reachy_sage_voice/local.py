"""A body with no robot: the voice pipeline over WAV files instead of ``ReachyMini.media``.

``FileMedia`` is the microphone and the speaker the transport asks for (``transport.ReachyMedia``):
16 kHz WAV files heard at the pace a microphone delivers them, then silence, and whatever is
spoken written to one 24 kHz WAV (the TTS's rate) when playing stops.
"""

import math
import time
import wave
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np
import numpy.typing as npt

from reachy_sage_voice.transport import to_float32, to_pcm16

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
