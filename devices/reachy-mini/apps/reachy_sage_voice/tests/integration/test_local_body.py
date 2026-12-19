"""The body with no robot and the real Sage kernel together: a clip in, a spoken reply out.

The kernel and the fake TTS are test_voice_kernel's ``rig``. Here the whole voice runs
(``local.talk``: microphone, VAD, STT client, kernel session, TTS client, speaker) over
``FileMedia``. The clip is a synthetic voice (NOTICE, "Test data"); the fake STT answers every
segment with HEARD, so the test pins the path and not what a speech model hears.
"""

import asyncio
import contextlib
import time
import wave

import numpy as np
import pytest
from rig import transcribes
from test_voice_kernel import APP, rig, wait_for  # noqa: F401 (a fixture)

from reachy_sage_voice import local
from reachy_sage_voice.transport import to_pcm16

pytestmark = pytest.mark.integration

CLIP = APP / "services/stt/fixtures/good-morning-little-robot.wav"
# Said to Sage by name: a body with no camera answers a first line only when it is for it
# (sage_device.gate); "Is the tea ready yet?" alone gets a look, which this body cannot show.
HEARD = "Sage, is the tea ready yet?"


def settings(rig, device="mock"):  # noqa: F811
    """Return the body's settings: the rig's kernel as ``device``, the fake STT and TTS."""
    return {"SAGE_VOICE_KERNEL_URL": f"http://127.0.0.1:{rig.process.device_port}",
            "SAGE_VOICE_KERNEL_TOKEN": rig.conformance.TOKENS[device],
            "SAGE_VOICE_STT_URL": rig.tts.url, "SAGE_VOICE_TTS_URL": rig.tts.url}


def test_a_clip_in_is_one_turn_heard_as_speech_and_a_spoken_reply_out(rig, tmp_path):  # noqa: F811
    transcribes(rig.tts, HEARD)
    out = tmp_path / "reply.wav"
    env = settings(rig)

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


def test_room_noise_with_no_voice_in_it_is_never_sent_to_be_transcribed_or_answered(rig, tmp_path):  # noqa: F811
    transcribes(rig.tts, HEARD)  # anything sent to the STT would become a line, and a reply
    noise, out = tmp_path / "noise.wav", tmp_path / "reply.wav"
    hiss = np.random.default_rng(0).normal(0, 0.01, 5 * local.IN_RATE).astype(np.float32)
    with wave.open(str(noise), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(local.IN_RATE)
        w.writeframes(to_pcm16(hiss))
    media = local.FileMedia([noise], out)

    async def go():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(local.talk(media, settings(rig)), media.seconds + 3)

    asyncio.run(go())
    assert media._given >= len(hiss)  # the body was running, and heard all of it
    assert [r["path"] for r in rig.tts.requests if r["method"] == "POST"] == []  # no STT, no TTS
    assert rig.journal("submitted", "reply") == []
    if out.exists():
        with wave.open(str(out)) as w:
            assert w.getnframes() == 0


LONG = ("One two three four five six seven eight nine ten. Red blue green pink grey gold tan teal "
        "lime rose. Cat dog cow pig hen fox bat owl ant bee.")


def test_a_line_spoken_over_a_long_reply_stops_it_and_is_answered_itself(
        rig, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("rig.WORD_S", 0.2)  # a 6 s reply: a slow machine stops it late, not never
    first, second = "Please count to twenty for me.", "Actually, tell me something else instead."
    rig.tts.script("POST", "/v1/audio/transcriptions", (200, {"text": first}),
                   (200, {"text": second}))
    rig.replies = {first: (LONG, {}), second: ("Sure. Here is a new answer.", {})}
    media = local.FileMedia([CLIP], tmp_path / "reply.wav")
    heard = {}

    def played():
        return sum(len(chunk) for chunk in media._played) / local.OUT_RATE

    def barge_in():
        wait_for(lambda: played() > 0, 20)
        time.sleep(0.5)  # the speaker stops about 1 s after this, 2 s on a busy machine
        media.hear(CLIP)
        wait_for(lambda: [r for r in rig.journal("result") if r["status"] == "interrupted"], 10)
        heard["s"] = played()
        return wait_for(lambda: [r for r in rig.journal("result") if r["status"] == "done"], 15)

    async def go():
        voice = asyncio.ensure_future(local.talk(media, settings(rig)))
        done = asyncio.ensure_future(asyncio.to_thread(barge_in))
        await asyncio.wait({voice, done}, return_when=asyncio.FIRST_COMPLETED)
        voice.cancel()
        return await asyncio.gather(done, voice, return_exceptions=True)

    finished, stopped = asyncio.run(go())
    assert not isinstance(finished, Exception), (finished, stopped)
    counting, other = rig.journal("submitted")
    assert (counting["text"], other["text"]) == (first, second)
    cut, answered = rig.journal("result")
    assert cut["status"] == "interrupted" and cut["turn_id"] == counting["turn_id"]
    assert cut["text"] and LONG.startswith(cut["text"]) and cut["text"] != LONG
    assert heard["s"] < 4.0  # the speaker stopped well short of the whole reply
    assert answered["status"] == "done" and answered["turn_id"] == other["turn_id"]
    assert rig.tts_inputs()[-1] == "Here is a new answer."


def test_two_bodies_that_hear_one_line_speak_one_answer_between_them(rig, tmp_path, caplog):  # noqa: F811
    transcribes(rig.tts, HEARD)  # both hear the same words
    outs = {device: tmp_path / f"{device}.wav" for device in ("mock", "phone")}

    def answered():
        done = [r for r in rig.journal("result") if r["status"] == "done"]
        if done:
            time.sleep(6)  # longer than a body waits on a busy kernel before it says so (5 s)
        return done

    async def go():
        voices = [asyncio.ensure_future(local.talk(local.FileMedia([CLIP], out),
                                                   settings(rig, device)))
                  for device, out in outs.items()]
        done = asyncio.ensure_future(asyncio.to_thread(wait_for, answered, 30))
        await asyncio.wait({*voices, done}, return_when=asyncio.FIRST_COMPLETED)
        for voice in voices:
            voice.cancel()
        return await asyncio.gather(done, *voices, return_exceptions=True)

    finished, *stopped = asyncio.run(go())
    assert not isinstance(finished, Exception), (finished, stopped)
    assert [r["path"] for r in rig.tts.requests].count("/v1/audio/transcriptions") == 2  # both did
    (submitted,) = rig.journal("submitted")
    assert caplog.text.count("kernel refused the turn: {'code': 'duplicate'") == 1  # the other's
    (reply,) = rig.journal("reply")
    assert [r["status"] for r in rig.journal("result")] == ["done"]
    assert " ".join(rig.tts_inputs()) == reply["text"]  # said once, and nothing else said
    seconds = {}
    for device, out in outs.items():
        if out.exists():
            with wave.open(str(out)) as w:
                seconds[device] = w.getnframes() / w.getframerate()
    loser = next(device for device in outs if device != submitted["source"])
    assert seconds[submitted["source"]] > 0.5 and not seconds.get(loser)
