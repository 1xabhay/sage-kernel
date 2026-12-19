"""Scripted conversations (tests/data/scenarios.yaml), played by Pipecat's eval harness: text mode.

The harness (``pipecat.evals``, 1.15) wraps no pipeline: it is a client that talks RTVI over a
WebSocket to a bot serving Pipecat's eval transport. So the bot here is the real ``SageProcessor``
between that transport's two ends, on a loopback port, with a scripted kernel. In text mode a
user line arrives as RTVI's ``send-text``: an interruption of whatever the bot was saying, then an
``LLMMessagesAppendFrame``. It never passes the VAD, the turn end or the STT; ``TextTurns`` makes
it the final transcript the STT would have sent. The reply is read from the ``LLMTextFrame``s the
processor gives the TTS.

Not covered here: the robot's transport, speech both ways, the barge-in policy (``onset.py``; the
interruption here is RTVI's own) and time to first audio. Those need the harness's audio mode,
which loads speech models.
"""

import asyncio
import copy
import socket
from pathlib import Path

import pytest
from pipecat.evals.scenario import EvalScenarioFile
from pipecat.evals.serializer import EvalSerializer
from pipecat.evals.session import EvalSession
from pipecat.evals.transport import EvalTransport, EvalTransportParams
from pipecat.frames.frames import LLMMessagesAppendFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner
from test_sage_processor import FakeSession, completed, delta, emote, reply

from reachy_sage_voice.sage import Playback, SageProcessor

SCENARIOS = EvalScenarioFile.load(Path(__file__).parent / "data" / "scenarios.yaml")
#: What the scripted kernel answers to each line it is sent; any other line gets nothing.
KERNEL = {
    "What colour is the sky today?": [{"effects": [reply(1, "The sky is blue today.")]}],
    "Remind me to water the ferns tonight.": [{"effects": [reply(1, "The ferns, tonight.")]}],
    "Remind me to water": [{"effects": [reply(1, "Water what?")]}],
    "Pass the salt.": [completed(emote(1, "attentive1"))],
    "Tell me a story about a fox.": [{"effects": [delta(0, "Once upon a time, ")]}],
    "Actually, what time is it?": [{"effects": [reply(2, "It is noon.")]}],
}
#: Turns the voice told the kernel to stop, which the harness cannot see: only a barge-in stops one.
STOPPED = {"voice/barge_in": 1}


class Kernel(FakeSession):
    async def start(self, turn_id, text, *args, **marks):
        admitted = await super().start(turn_id, text, *args, **marks)
        self.polls += copy.deepcopy(KERNEL.get(text, []))
        return admitted


class TextTurns(FrameProcessor):
    """The harness's text turn as the STT's final transcript."""

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMMessagesAppendFrame):
            frame = TranscriptionFrame(text=frame.messages[-1]["content"], user_id="you",
                                       timestamp="")
            frame.face = True  # someone in view, as test_sage_processor's heard()
        await self.push_frame(frame, direction)


async def play(scenario, session):
    """Serve the voice to the harness for one scenario; the harness ends it when done."""
    async def play_emote(name, sound):
        pass
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    # ponytail: EvalTransport is deprecated since 1.13 (Pipecat 1.15, pinned). Its successor wants
    # a FastAPI app to accept the WebSocket; move to it when the pin moves.
    transport = EvalTransport(EvalTransportParams(serializer=EvalSerializer()),
                              host="127.0.0.1", port=port)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(PipelineWorker(Pipeline([
        transport.input(),
        TextTurns(),
        SageProcessor(session, play_emote, Playback(), hold_s=1.5),
        transport.output(),
    ]), idle_timeout_secs=None))
    bot = asyncio.ensure_future(runner.run())
    result = await EvalSession.from_scenario(scenario, f"ws://127.0.0.1:{port}").run()
    await asyncio.wait_for(bot, 5.0)
    return result


@pytest.mark.filterwarnings("ignore:`EvalTransport` is deprecated:DeprecationWarning")
@pytest.mark.parametrize("scenario", list(SCENARIOS), ids=lambda scenario: scenario.name)
def test_scenario(scenario):
    session = Kernel()
    result = asyncio.run(play(scenario, session))
    assert result.passed, "\n".join(map(str, result.failures))
    assert len(session.stops) == STOPPED.get(scenario.name, 0)
