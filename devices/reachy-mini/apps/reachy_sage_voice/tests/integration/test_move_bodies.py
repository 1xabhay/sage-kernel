"""Two voice bodies and the real Sage kernel: "move to the robot", and the talk goes on there.

Preregistered §51, pass line 2: ten moves, five each way. Both bodies are the whole voice with no
robot (``local.talk`` over ``FileMedia``: microphone, VAD, STT client, gate, kernel session, TTS
client, speaker), each with its own token, into one kernel. One is this Mac as it declares itself
("laptop"); the other declares the robot's names (``manifest.CALLED``), and is not the robot's
own app: no head, no camera, no motors.

The speech-to-text is scripted, so what a speech model makes of the words is not tested. The one
fake STT answers both bodies, so the test lets one body hear at a time and says first what that
clip "is": two bodies that hear one sentence at once are the kernel's own tests
(tests/test_move.py, conformance). The model is a fake that can only say a word its prompt holds.
"""

import asyncio
import json
import re
import time

import pytest
from rig import transcribes
from test_local_body import CLIP, settings
from test_voice_kernel import rig, wait_for  # noqa: F401 (a fixture)

from reachy_sage_voice import local
from reachy_sage_voice.manifest import CALLED

pytestmark = pytest.mark.integration

WORDS = ("apple", "birch", "cedar", "daisy", "ember",
         "fennel", "garnet", "hazel", "iris", "juniper")
TO_ROBOT = ("Move to the robot.", "Sage, go to the robot.", "Can you move to the robot?",
            "Switch to Reachy.", "Okay, move over to the robot please.")
TO_LAPTOP = ("Come back to the laptop.", "Move to the laptop.", "Go back to the Mac.",
             "Sage, come back to my laptop.", "Please switch to the computer now.")
SENTENCE = {"reachy": "I'm on the robot now.", "mock": "I'm on the laptop now."}


def test_ten_moves_between_two_voice_bodies_five_each_way(
        rig, tmp_path, monkeypatch, caplog):  # noqa: F811
    words = rig.conformance.words

    def model(messages):
        """Say the round's word only if the prompt holds it."""
        line = words(messages[-1]).split("\n")[0]
        if asked := re.search(r"What is the word for round (\d+)\?", line):
            told = re.search(rf"word for round {asked[1]} is (\w+)", json.dumps(messages))
            return (f"It is {told[1]}." if told else "I do not know."), {}
        told = re.search(r"word for round (\d+) is", line)
        return (f"Round {told[1]}, noted." if told else "Heard: " + line), {}
    rig.conformance.answer = model

    session = local.Session

    def named(client, manifest):
        """Return the session; the body with the robot's token is called what the robot is."""
        if client.token == rig.conformance.TOKENS["reachy"]:
            manifest = {**manifest, "called": list(CALLED)}
        return session(client, manifest)
    monkeypatch.setattr(local, "Session", named)
    media = {device: local.FileMedia([], tmp_path / f"{device}.wav")
             for device in ("mock", "reachy")}

    def replies(device):
        done = {r["sequence"] for r in rig.journal("result") if r["status"] == "done"}
        return [r["text"] for r in rig.journal("reply")
                if r["target"] == device and r["sequence"] in done]

    def heard():
        return [r["path"] for r in rig.tts.requests].count("/v1/audio/transcriptions")

    def hear(device, line):
        """Let ``device`` hear ``line`` and wait until it is transcribed."""
        before = heard()
        transcribes(rig.tts, line)
        media[device].hear(CLIP)
        wait_for(lambda: heard() > before, 15)

    def answered(device, line, by=None):
        """Let ``device`` hear ``line``; return what ``by`` (itself) then said, to the end."""
        before = len(replies(by or device))
        hear(device, line)
        return wait_for(lambda: replies(by or device)[before:], 20)

    def moves():
        wait_for(lambda: all(m._given > 0 for m in media.values()), 60)  # both microphones are read
        passed = []
        for round_, word in enumerate(WORDS):
            old, target = ("mock", "reachy") if round_ % 2 == 0 else ("reachy", "mock")
            line = (TO_ROBOT if target == "reachy" else TO_LAPTOP)[round_ // 2]
            told = answered(old, f"The word for round {round_} is {word}.")
            assert told == [f"Round {round_}, noted."]
            asked, spoken = len(rig.provider.requests), len(replies(old))
            # The target says the fixed sentence, and the body that heard the line says nothing.
            assert answered(old, line, by=target) == [SENTENCE[target]], (round_, line)
            # The next spoken line from the old body gets no reply.
            submitted = len(rig.journal("submitted"))
            hear(old, "Are you still there?")
            time.sleep(2.0)  # a reply would have started by now: the fake model answers at once
            assert len(rig.journal("submitted")) == submitted and len(replies(old)) == spoken
            assert len(rig.provider.requests) == asked  # the model was never asked
            # The next line from the target is answered, with the fact told before the move.
            assert answered(target, f"What is the word for round {round_}?") == [
                f"It is {word}."]
            passed.append(line)
        return passed

    async def go():
        voices = [asyncio.ensure_future(local.talk(media[device], settings(rig, device)))
                  for device in media]
        done = asyncio.ensure_future(asyncio.to_thread(moves))
        await asyncio.wait({*voices, done}, return_when=asyncio.FIRST_COMPLETED)
        for voice in voices:
            voice.cancel()
        return await asyncio.gather(done, *voices, return_exceptions=True)

    passed, *stopped = asyncio.run(go())
    assert not isinstance(passed, Exception), (passed, stopped)
    assert len(passed) == 10
    # Every reply was spoken by the body it was for, and nothing else was said.
    assert " ".join(rig.tts_inputs()) == " ".join(r["text"] for r in rig.journal("reply"))
    # Refused, so its body said nothing: each move line, and the old body's line after it.
    assert caplog.text.count("kernel refused the turn: {'code': 'moved'") == 20
    assert [r["reason"] for r in rig.journal("proactive")] == ["move"] * 10
