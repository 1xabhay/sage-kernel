"""A body with no robot: the voice pipeline over WAV files or this computer's own microphone.

    python -m reachy_sage_voice.local --in a.wav [b.wav] --out reply.wav

hears the files as one side of a conversation and writes what Sage says back. With no ``--in`` it
talks on the default microphone and speaker until interrupted (``make talk``). The settings are
the voice's own (README, "Settings"); the kernel token is this body's own device token.

``FileMedia`` is the microphone and the speaker the transport asks for (``transport.ReachyMedia``):
16 kHz WAV files heard at the pace a microphone delivers them, then silence, and whatever is
spoken written to one 24 kHz WAV (the TTS's rate) when playing stops. ``DeviceMedia`` is the
same over the Reachy SDK's GStreamer audio, which with no robot's sound card opens the default
devices with WebRTC echo cancellation (reachy_mini 1.14, ``media/audio_gstreamer.py``).
"""

import argparse
import asyncio
import contextlib
import logging
import math
import os
import signal
import sys
import time
import wave
import webbrowser
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

import numpy as np
import numpy.typing as npt
from sage_device.kernel import KernelClient, Session

from reachy_sage_voice import obs as obs_
from reachy_sage_voice.__main__ import check, load_settings
from reachy_sage_voice.pipeline import REQUIRED, RobotLinkLostError, run
from reachy_sage_voice.transport import to_float32, to_pcm16
from reachy_sage_voice.window import READY, Shown, Window

#: What this body declares to the kernel (protocol §2): it hears and speaks, and nothing else.
#: SAGE_VOICE_LOCAL_BODY replaces the description, for another body with the same parts.
MANIFEST = {
    "senses": ["speech"], "tools": [],
    "body": ("A Mac computer: its microphone and speaker, or the person's earbuds. "
             "No camera, no screen of your own, nothing that moves."),
    # Said by the kernel itself, word for word (protocol §2): each is true of this body.
    "parts": [
        {"name": "microphone", "words": ["microphone", "microphones", "mic", "mics"],
         "say": "I have a microphone: this Mac's, or your earbuds'. It is how I hear you.",
         "off": ("My microphone stays on: I can't turn it off. "
                 "To stop me, press Stop in the window.")},
        {"name": "speaker", "words": ["speaker", "speakers"],
         "say": "I have a speaker: this Mac's, or your earbuds'. It is how you hear me.",
         "off": "I can't turn my speaker down or off. The volume keys on this Mac can."},
    ],
    "output": {"medium": "speech"},
    # What people call this body: "come back to the laptop" moves the conversation here
    # (protocol §3, Move).
    "called": ["laptop", "mac", "computer"],
}

IN_RATE, OUT_RATE = 16000, 24000
#: Printed before the microphone opens: the first time takes a minute, with nothing on screen.
STARTING_LINE = "Starting the microphone and speaker. The first time takes about a minute."
#: Printed once the window is open: Control-C is not known to everyone.
STOP_LINE = "To stop: press Control-C here, or Stop in the window."
#: Printed when this Mac's microphone gives nothing: no audio at all, or ``ZEROS_S`` of exact zeros.
NO_SOUND_LINE = ("I hear nothing from the microphone. Open System Settings, Privacy & Security, "
                 "Microphone, and turn on the app you started Sage from: Sage or Terminal. "
                 "Then start Sage again.")
#: A live microphone's noise is never exactly zero this long, in seconds, however quiet the room.
#: ponytail: that macOS gives zeros when it refuses the microphone is a guess, not yet seen.
ZEROS_S = 10
#: What one read returns: 20 ms, as the robot's microphone delivers.
CHUNK = IN_RATE // 50
#: Silence after each file, so one file is one turn.
#: ponytail: fixed; a reply longer than a file plus this is talked over by the next file.
GAP_S = 1.0


class FileMedia:
    """WAV files as the microphone, a WAV file as the speaker."""

    def __init__(self, sources: Iterable[str | Path], out: str | Path,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """Read every file in ``sources`` now; a file that is not 16 kHz 16-bit is refused."""
        clips = [np.zeros(0, dtype=np.float32), *map(self._clip, sources)]
        self._audio, self._out, self._clock = np.concatenate(clips), Path(out), clock
        self.seconds = len(self._audio) / IN_RATE  # how long the files take to hear
        self._started, self._given = math.inf, 0
        self._played: list[npt.NDArray[np.float32]] = []

    @staticmethod
    def _clip(source: str | Path) -> npt.NDArray[np.float32]:
        """Return one file as mono samples, and the silence after it."""
        with wave.open(str(source)) as w:
            if (w.getframerate(), w.getsampwidth()) != (IN_RATE, 2):
                raise ValueError(f"{source}: the voice hears 16 kHz 16-bit WAV, this is "
                                 f"{w.getframerate()} Hz {8 * w.getsampwidth()}-bit")
            samples = to_float32(w.readframes(w.getnframes())).reshape(-1, w.getnchannels())
        return np.concatenate([samples.mean(axis=1, dtype=np.float32),
                               np.zeros(int(GAP_S * IN_RATE), dtype=np.float32)])

    def hear(self, source: str | Path) -> None:
        """Hear ``source`` from now on, in place of whatever was left to hear."""
        self._audio = np.concatenate([np.zeros(self._given, dtype=np.float32), self._clip(source)])

    def start_recording(self) -> None:
        """Start the clock the files are heard by."""
        self._started = self._clock()

    def stop_recording(self) -> None:
        """Nothing to release."""

    def get_audio_sample(self) -> npt.NDArray[np.float32] | None:
        """Return the next 20 ms once all of it is due, None until then; silence after the files.

        Never less: the transport reads again at once, and thousands of scraps a second queue
        ahead of the VAD, where an interruption then waits its turn behind them.
        """
        if int((self._clock() - self._started) * IN_RATE) - self._given < CHUNK:
            return None
        chunk = self._audio[self._given:self._given + CHUNK]
        self._given += CHUNK
        return np.pad(chunk, (0, CHUNK - len(chunk)))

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


class DeviceMedia:
    """The SDK's audio object as the transport's media: every name is the SDK's own, but one."""

    def __init__(self, audio) -> None:
        """Wrap ``audio``, a ``reachy_mini.media.audio_gstreamer.GStreamerAudio``."""
        self._audio = audio
        self._zeros = 0  # samples of exactly zero in a row
        self.level = 0.0  # how loud the last samples were, 0 to 1 (window.py)
        # What the window says (window.py): READY once the microphone is read, NO_SOUND_LINE while
        # it gives nothing but zeros.
        self.note = ""

    def __getattr__(self, name: str):
        """Hand every other call to the SDK's audio."""
        return getattr(self._audio, name)

    def get_audio_sample(self) -> npt.NDArray[np.float32] | None:
        """Return what the microphone has; say it once when that has been nothing but zeros."""
        samples = self._audio.get_audio_sample()
        if samples is not None:
            if not self.note:  # the pipeline reads the microphone: everything is up
                self.note = READY
                print(READY, flush=True)
            self.level = float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0
            before = self._zeros
            self._zeros = 0 if samples.any() else before + len(samples)
            if before < ZEROS_S * IN_RATE <= self._zeros:
                print(NO_SOUND_LINE, flush=True)
                self.note = NO_SOUND_LINE  # the window shows it too: the person is looking there
            elif not self._zeros:
                self.note = READY
        return samples

    def push_audio_sample(self, data: npt.NDArray[np.float32]) -> None:
        """Play mono on every channel: the SDK's MediaManager does this, its audio class not."""
        if data.ndim == 1:
            data = np.column_stack((data,) * self._audio.get_output_channels())
        self._audio.push_audio_sample(data)


def sdk_audio():
    """Open the default microphone and speaker. Imported here: files need no GStreamer."""
    print(STARTING_LINE, flush=True)  # the first time, GStreamer scans its plugins in silence
    from reachy_mini.media.audio_gstreamer import GStreamerAudio

    return GStreamerAudio()


async def talk(media, env: Mapping[str, str] = os.environ) -> None:
    """Run the voice on ``media`` as this body, until cancelled."""
    token = env.get("SAGE_VOICE_LOCAL_TOKEN") or env.get("SAGE_VOICE_KERNEL_TOKEN", "")
    client = KernelClient(env.get("SAGE_VOICE_KERNEL_URL", ""), token)
    # SAGE_OBS_URL: Sage runs this Mac's OBS (obs.py); its scenes are read once, now.
    obs, tools = await obs_.from_env(env)
    manifest = {**MANIFEST, "tools": tools}
    if other := env.get("SAGE_VOICE_LOCAL_BODY"):  # what this Mac says of its parts is not its
        manifest = {**manifest, "body": other}
        del manifest["parts"], manifest["called"]
    if isinstance(media, DeviceMedia):  # someone is there to look; files have no one
        # Stop in the window is Control-C, from the window's thread: the same clean end.
        window = Window(lambda: media.level, note=lambda: media.note,
                        stop=lambda: os.kill(os.getpid(), signal.SIGINT))
        webbrowser.open(window.url)
        print(STOP_LINE, flush=True)
        session: Session = Shown(client, manifest, window)
    else:
        session = Session(client, manifest)
    # Whoever it hears is in front of it: with no camera and no head to tilt, the gate's look at a
    # first line it is unsure of would be silence.
    # ponytail: so a TV is answered too; a voiceprint or a camera is what tells them apart.
    env = {**env, "SAGE_VOICE_FACE_S": "inf"}
    await run(media, lambda name, sound: None, {}, env, session=session, obs=obs)


def main(argv: list[str] | None = None) -> None:
    """Hear the WAV files, write the reply, and stop; with no files, talk until interrupted."""
    parser = argparse.ArgumentParser(prog="python -m reachy_sage_voice.local", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="sources", nargs="+", metavar="WAV",
                        help="what the body hears: 16 kHz 16-bit WAV files, one turn each; "
                             "without it, the default microphone and speaker")
    parser.add_argument("--out", metavar="WAV", help="what Sage says, 24 kHz: with --in")
    # ponytail: a fixed wait, not "the reply has ended"; raise it for a slow model or a long answer.
    parser.add_argument("--wait", type=float, default=15.0, metavar="S",
                        help="seconds to go on after the last file, for the reply (default 15)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    load_settings()
    if os.environ.get("SAGE_VOICE_LOCAL_TOKEN"):  # its own: a Mac with no robot has no other
        os.environ["SAGE_VOICE_KERNEL_TOKEN"] = os.environ["SAGE_VOICE_LOCAL_TOKEN"]
    if bool(args.sources) != bool(args.out):
        parser.error("--in and --out go together")
    if args.sources:
        media = FileMedia(args.sources, args.out)
        limit = media.seconds + args.wait
    else:
        check(os.environ, REQUIRED, None)  # before any device is opened
        media, limit = DeviceMedia(sdk_audio()), None
    # Heard, answered, and the reply is written; or Ctrl-C on the devices.
    try:
        with contextlib.suppress(TimeoutError, KeyboardInterrupt):
            asyncio.run(asyncio.wait_for(talk(media), limit))
    except RobotLinkLostError:  # with no robot only the microphone can be lost
        sys.exit(NO_SOUND_LINE)


if __name__ == "__main__":
    main()
