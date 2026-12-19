"""The body with no robot and the real Sage kernel together: a clip in, a spoken reply out.

The kernel and the fake TTS are test_voice_kernel's ``rig``. Here the whole voice runs
(``local.talk``: microphone, VAD, STT client, kernel session, TTS client, speaker) over
``FileMedia``. The clip is a synthetic voice (NOTICE, "Test data"); the fake STT answers every
segment with HEARD, so the test pins the path and not what a speech model hears.
"""

import asyncio
import wave

import pytest
from rig import transcribes
from test_voice_kernel import APP, rig, wait_for  # noqa: F401 (a fixture)

from reachy_sage_voice import local

pytestmark = pytest.mark.integration

CLIP = APP / "services/stt/fixtures/good-morning-little-robot.wav"
HEARD = "Is the tea ready yet?"


def test_a_clip_in_is_one_turn_heard_as_speech_and_a_spoken_reply_out(rig, tmp_path):  # noqa: F811
    transcribes(rig.tts, HEARD)
    out = tmp_path / "reply.wav"
    env = {"SAGE_VOICE_KERNEL_URL": f"http://127.0.0.1:{rig.process.device_port}",
           "SAGE_VOICE_KERNEL_TOKEN": rig.conformance.TOKENS["mock"],
           "SAGE_VOICE_STT_URL": rig.tts.url, "SAGE_VOICE_TTS_URL": rig.tts.url}

    def said():
        return [r for r in rig.journal("result") if r["status"] == "done"]

    async def go():
        voice = asyncio.ensure_future(local.talk(local.FileMedia([CLIP], out), env))
        done = asyncio.ensure_future(asyncio.to_thread(wait_for, said, 30))
        await asyncio.wait({voice, done}, return_when=asyncio.FIRST_COMPLETED)
        voice.cancel()
        return await asyncio.gather(done, voice, return_exceptions=True)

    finished, stopped = asyncio.run(go())
    assert not isinstance(finished, Exception), (finished, stopped)
    (submitted,) = rig.journal("submitted")
    assert submitted["text"] == HEARD and submitted["input"]["medium"] == "speech"
    assert submitted["source"] == "mock"
    (result,) = rig.journal("result")
    assert result["status"] == "done"
    with wave.open(str(out)) as w:
        assert w.getnframes() / w.getframerate() > 0.5
