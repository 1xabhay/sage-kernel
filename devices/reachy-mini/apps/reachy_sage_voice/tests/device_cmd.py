"""The body with no robot, driven as the kernel's device conformance suite drives a body.

    SAGE_DEVICE_CMD="uv run python tests/device_cmd.py" (the Makefile's ``conformance`` target)

The suite (conformance/test_device.py at the repo root) gives the kernel's address and a token in
``SAGE_KERNEL_URL`` and ``SAGE_TOKEN``, writes what a person says to stdin, a line each, and reads
what the body shows from stdout. This body hears and speaks, so: each line is heard as the golden
clip (``FileMedia.hear``) with a fake STT that transcribes it as that line, and each reply is
printed, as the text the fake TTS was given to say, when the body reports its result.
The suite's person talks to the body, so each line is heard with someone in view: the gate
(``sage_device.gate``) answers it, where a line from nobody it can see only gets a look.
"""

import asyncio
import contextlib
import os
import sys
import tempfile
import time
from pathlib import Path

from rig import speaks, transcribes
from sage_device.kernel import Session

from reachy_sage_voice import local, pipeline

from conftest import scripted_server

CLIP = Path(__file__).resolve().parents[1] / "services/stt/fixtures/good-morning-little-robot.wav"


async def main(fake, out: str) -> None:
    speaks(fake)
    report = Session.result

    async def result(self, *args, **kwargs):
        await report(self, *args, **kwargs)
        said = [r["body"]["input"] for r in fake.requests if r["path"] == "/dev/captioned_speech"]
        fake.requests.clear()
        print(" ".join(said), flush=True)
    Session.result = result
    media = local.FileMedia([], out)
    voice = asyncio.ensure_future(local.talk(media, {
        "SAGE_VOICE_KERNEL_URL": os.environ["SAGE_KERNEL_URL"],
        "SAGE_VOICE_KERNEL_TOKEN": os.environ["SAGE_TOKEN"],
        "SAGE_VOICE_STT_URL": fake.url, "SAGE_VOICE_TTS_URL": fake.url, "SAGE_VOICE_FACE_S": "60"}))
    while line := await asyncio.to_thread(sys.stdin.readline):
        transcribes(fake, line.strip())
        pipeline._face_at = time.monotonic()  # someone in view, as test_scenarios' lines
        media.hear(CLIP)
    voice.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await voice


if __name__ == "__main__":
    with contextlib.contextmanager(scripted_server)() as fake, tempfile.TemporaryDirectory() as tmp:
        asyncio.run(main(fake, tmp + "/said.wav"))
