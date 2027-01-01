"""Real volume on the robot: fixed code changes it, reads it back and says what it read.

The robot is a stand-in: the daemon's ``GET /api/volume/current`` on the scripted server, and a
``send`` in place of the SDK's silent ``SetVolumeCmd``. What only the robot can show (that the
setting changes what is heard) is not claimed here.
"""

import pytest
from pipecat.frames.frames import BotStartedSpeakingFrame, BotStoppedSpeakingFrame
from pipecat.tests.utils import SleepFrame
from test_commands import FakeExecutor, make
from test_manifest import MOVES
from test_sage_processor import TURN, FakeSession, acts, aside, heard, reply, run, spoken

from reachy_sage_voice.executor import VOLUME_FLOOR, VOLUME_STEP, daemon_volume
from reachy_sage_voice.grammar import Command, Context, KernelTurn, plan_for, route
from reachy_sage_voice.manifest import manifest
from reachy_sage_voice.plan import Step
from reachy_sage_voice.sage import NO_VOLUME_LINE, Playback, SageProcessor, volume_line
from reachy_sage_voice.skills import BODY_PLAN

DOWN, UP = (Step("volume", "down"),), (Step("volume", "up"),)
CURRENT, SET = "/api/volume/current", "/api/volume/set"

#: Plain volume wordings: each reaches the volume code.
VOLUME = [
    ("Volume down.", DOWN),
    ("Sage, volume down.", DOWN),
    ("Lower your volume.", DOWN),
    ("Can you lower your volume please?", DOWN),
    ("Be quieter.", DOWN),
    ("Reachy, be a bit quieter.", DOWN),
    ("Turn your volume down.", DOWN),
    ("Turn down your volume.", DOWN),
    ("Volume up.", UP),
    ("Louder.", UP),
    ("Okay, speak louder.", UP),
    ("Sage, turn your volume up.", UP),
]

#: Ordinary lines with "volume", "loud", "quiet" or "down": none reaches it.
NOT_VOLUME = [
    "Turn it down.",  # the TV? the music?
    "Turn down the offer.",
    "What volume is that book?",
    "Turn the volume down on the TV.",
    "It's too loud in here.",
    "Is the music too loud?",
    "Be quiet.",  # not a level: the kernel's
    "I love quiet mornings.",
    "Sit down.",
    "Look down.",  # a command, of the head
    "I told Sage, volume down.",  # reported
    "Sage, don't lower your volume.",
]


class Speaker:
    """The robot's speaker level, read over HTTP as the daemon serves it and set by ``send``."""

    def __init__(self, server, level, obeys=lambda asked: asked, reads=()):
        self.server, self.level, self.obeys, self.sent = server, level, obeys, []
        reads = list(reads)  # scripted statuses for the first reads; then 200
        server.script("GET", CURRENT, lambda _: (
            (reads.pop(0) if reads else 200),
            {"volume": self.level, "platform": "Linux", "device": "reachy_mini_audio"}))
        self.change = daemon_volume(server.url + CURRENT, self.send, settle_s=0.05)

    def send(self, asked):
        self.sent.append(asked)
        self.level = self.obeys(asked)

    def no_test_sound(self):
        """Only the read route was called: never the HTTP set route, which plays a sound."""
        requests = [(r["method"], r["path"]) for r in self.server.requests]
        return bool(requests) and set(requests) == {("GET", CURRENT)}


# --- 1: what reaches the volume code --------------------------------------------------------------


def test_twelve_of_each():
    assert len(VOLUME) == len(NOT_VOLUME) == 12
    assert all(any(w in text.lower() for w in ("volume", "loud", "quiet", "down"))
               for text in NOT_VOLUME)


@pytest.mark.parametrize("text, plan", VOLUME)
def test_a_plain_volume_line_reaches_the_volume_code(text, plan):
    assert plan_for(text) == plan
    assert route(text, Context()) == Command(plan)


@pytest.mark.parametrize("text", NOT_VOLUME)
def test_an_ordinary_line_does_not(text):
    assert all(step.skill != "volume" for step in plan_for(text) or ())


def test_without_a_body_a_volume_line_is_the_kernels():
    assert route("Volume down.", Context(body=False)) == KernelTurn("Volume down.")


# --- 2: the sentence states the level read, never the level asked for -----------------------------


def test_down_from_60_reads_40_and_says_40(http_server):
    speaker = Speaker(http_server, 60)
    assert volume_line(speaker.change("down")) == "My volume is at 40 percent."
    assert speaker.sent == [60 - VOLUME_STEP] and speaker.no_test_sound()


def test_up_says_the_level_read(http_server):
    speaker = Speaker(http_server, 60)
    assert volume_line(speaker.change("up")) == "My volume is at 80 percent."
    assert speaker.sent == [80] and speaker.no_test_sound()


def test_a_robot_that_lands_elsewhere_is_quoted_not_the_level_asked_for(http_server):
    speaker = Speaker(http_server, 60, obeys=lambda asked: asked - 3)  # a mixer's own steps
    line = volume_line(speaker.change("down"))
    assert speaker.sent == [40] and line == "My volume is at 37 percent." and "40" not in line


def test_a_set_that_changes_nothing_says_still_at_the_level_read(http_server):
    speaker = Speaker(http_server, 60, obeys=lambda asked: 60)
    assert volume_line(speaker.change("down")) == "My volume is still at 60 percent."
    assert speaker.sent == [40] and speaker.no_test_sound()


def test_a_set_the_link_refuses_says_still_at_the_level_read(http_server):
    def refuse(asked):
        raise ConnectionError("Lost connection with the server.")

    http_server.script("GET", CURRENT, (200, {"volume": 60}))
    change = daemon_volume(http_server.url + CURRENT, refuse, settle_s=0.05)
    assert volume_line(change("down")) == "My volume is still at 60 percent."


@pytest.mark.parametrize("reads, sent", [((500,), []),  # the first read fails: nothing is set
                                         ((200, 500), [40])])  # the read-back fails
def test_a_read_that_fails_says_so_with_no_number(http_server, reads, sent):
    speaker = Speaker(http_server, 60, reads=reads)
    line = volume_line(speaker.change("down"))
    assert line == NO_VOLUME_LINE == "I couldn't check my volume."
    assert not any(c.isdigit() for c in line) and speaker.sent == sent
    assert speaker.no_test_sound()


def test_a_reading_that_is_no_level_is_a_failed_read(http_server):
    http_server.script("GET", CURRENT, (200, {"volume": -1}))
    assert daemon_volume(http_server.url + CURRENT, lambda asked: None)("down") is None


# --- 3: the lowest step, and the top --------------------------------------------------------------


def test_at_the_lowest_step_down_changes_nothing_and_says_still_at(http_server):
    speaker = Speaker(http_server, VOLUME_FLOOR)
    assert volume_line(speaker.change("down")) == f"My volume is still at {VOLUME_FLOOR} percent."
    assert speaker.sent == [] and speaker.no_test_sound()


def test_down_stops_at_the_lowest_step_and_never_raises_a_level_set_below_it(http_server):
    speaker = Speaker(http_server, VOLUME_FLOOR + 5)
    assert volume_line(speaker.change("down")) == f"My volume is at {VOLUME_FLOOR} percent."
    speaker = Speaker(http_server, VOLUME_FLOOR - 10)  # set lower on the dashboard
    line = volume_line(speaker.change("down"))
    assert line == f"My volume is still at {VOLUME_FLOOR - 10} percent."
    assert speaker.sent == []


def test_up_stops_at_100(http_server):
    speaker = Speaker(http_server, 90)
    assert volume_line(speaker.change("up")) == "My volume is at 100 percent."
    assert volume_line(speaker.change("up")) == "My volume is still at 100 percent."
    assert speaker.sent == [100]


# --- the spoken command, end to end ---------------------------------------------------------------


def body(speaker):
    executor = FakeExecutor()
    executor.volume = speaker.change
    return executor


def test_volume_down_by_voice_changes_it_and_says_the_level_with_no_kernel_turn(http_server):
    speaker, session = Speaker(http_server, 60), FakeSession()
    executor = body(speaker)
    down, _ = run(make(session, executor), [heard("Sage, volume down."), SleepFrame(0.5)])
    line = "My volume is at 40 percent."
    assert spoken(down) == [line] and speaker.sent == [40]
    assert session.started == [] and executor.plans == []  # no model, no move
    assert acts(session) == [aside(line)]  # the kernel is told what was said
    assert speaker.no_test_sound()


def test_twice_goes_down_twice_then_stays_at_the_lowest_step(http_server):
    speaker, session = Speaker(http_server, 60), FakeSession()
    down, _ = run(make(session, body(speaker)), [
        heard("Volume down."), SleepFrame(0.5), heard("Volume down."), SleepFrame(0.5),
        heard("Volume down."), SleepFrame(0.5)])
    assert spoken(down) == ["My volume is at 40 percent.", "My volume is at 20 percent.",
                            "My volume is still at 20 percent."]
    assert speaker.sent == [40, 20]


def test_a_body_with_no_volume_wired_says_it_could_not_check():
    from fake_mini import FakeMini

    from reachy_sage_voice.executor import Executor

    default = Executor(FakeMini()).volume  # until live() wires the robot's
    assert default("down") is None
    session, executor = FakeSession(), FakeExecutor()
    executor.volume = default
    down, _ = run(make(session, executor), [heard("Volume up."), SleepFrame(0.3)])
    assert spoken(down) == [NO_VOLUME_LINE]


# --- 4: the model's tool runs the same code and ends with the same sentence -----------------------


class Played(SageProcessor):
    """With BotSpeech's part (after the speaker, not in this rig): audio ending frees the voice."""

    async def process_frame(self, frame, direction):
        if isinstance(frame, BotStoppedSpeakingFrame):
            self._playback.speaking = self._playback.queued = False
            self._playback.mark_boundary()
        await super().process_frame(frame, direction)


def played(session, speaker):
    return Played(session, lambda name, sound: None, Playback(), executor=body(speaker))


#: The reply's audio plays and ends: the read-back waits for it.
PLAYED = [SleepFrame(0.3), BotStartedSpeakingFrame(), SleepFrame(0.05), BotStoppedSpeakingFrame(),
          SleepFrame(0.3)]


def volume_tool(sequence, direction, stale=False):
    return {"sequence": sequence, "kind": "volume", "turn_id": TURN,
            "input": {"direction": direction}, "stale": stale}


def test_a_volume_tool_call_runs_the_same_code_and_ends_with_the_read_back(http_server):
    speaker = Speaker(http_server, 60)
    session = FakeSession([{"effects": [reply(40, "Sure, going easier on your ears."),
                                        volume_tool(41, "down")]}])
    down, _ = run(played(session, speaker), [heard("That's a lot for my ears."), *PLAYED])
    line = "My volume is at 40 percent."
    assert len(session.started) == 1 and speaker.sent == [40]
    assert spoken(down) == ["Sure, going easier on your ears.", line]  # the read-back comes last
    assert {"sequence": 41, "status": "done", "text": line} in session.results
    assert acts(session) == [aside(line)]
    assert speaker.no_test_sound()


def test_the_tool_says_what_was_read_when_nothing_changed(http_server):
    speaker = Speaker(http_server, 60, obeys=lambda asked: 60)
    session = FakeSession([{"effects": [reply(40, "Louder it is!"), volume_tool(41, "up")]}])
    down, _ = run(played(session, speaker), [heard("I can barely hear you."), *PLAYED])
    assert spoken(down)[-1] == "My volume is still at 60 percent."
    assert speaker.sent == [80]


def test_a_stale_or_malformed_tool_call_changes_nothing_and_says_nothing(http_server):
    for effect, reason in [(volume_tool(41, "down", stale=True), "stale"),
                           (volume_tool(41, "off"), "invalid")]:
        speaker = Speaker(http_server, 60)
        session = FakeSession([{"effects": [reply(40, "Okay."), effect]}])
        down, _ = run(make(session, body(speaker)), [heard("Easy on my ears?"), SleepFrame(0.3)])
        assert {"sequence": 41, "status": "failed", "reason": reason} in session.results
        assert speaker.sent == [] and spoken(down) == ["Okay."] and http_server.requests == []
        http_server.requests.clear()


# --- 6: the manifest gains one tool, and nothing else ---------------------------------------------


def test_a_body_that_moves_declares_one_more_tool_and_nothing_else_changes():
    declared = manifest(MOVES, body=True)
    names = [tool["name"] for tool in declared["tools"]]
    assert names.count("volume") == 1 and declared["tools"][-1] == BODY_PLAN
    tool = declared["tools"][names.index("volume")]
    assert tool["inputSchema"] == {
        "type": "object", "properties": {"direction": {"type": "string", "enum": ["down", "up"]}},
        "required": ["direction"]}
    assert tool["interruptible"] is False and 0 < tool["max_s"] <= 10
    assert isinstance(tool["description"], str) and len(tool["description"]) <= 120
    # Without it the manifest is what it was: the other tools, the body, the parts.
    rest = {**declared, "tools": [t for t in declared["tools"] if t["name"] != "volume"]}
    assert [t["name"] for t in rest["tools"]] == ["emote", "voice_style", "vocal", "body_plan"]
    assert "volume" not in [t["name"] for t in manifest(MOVES)["tools"]]  # no body: not declared
    speaker = next(part for part in declared["parts"] if part["name"] == "speaker")
    assert speaker == {"name": "speaker", "words": ["speaker", "speakers"],
                       "say": "I have a speaker. It is how you hear me.",
                       "off": "I can't turn my speaker down or off."}  # kept until the robot check


# --- the wiring on the robot ----------------------------------------------------------------------


def test_the_robot_app_wires_the_read_route_and_the_silent_set_command(monkeypatch):
    import test_run

    from reachy_sage_voice import executor as executors

    wired, sent = {}, []

    class Robot(test_run.Robot):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.client.send_command = sent.append

    monkeypatch.setattr(test_run, "Robot", Robot)
    monkeypatch.setattr(executors, "daemon_volume",
                        lambda url, send: wired.update(url=url, send=send) or "the change")
    _, ran = test_run.start(test_run.ENV)
    assert wired["url"] == "http://reachy-mini.lan:8000" + CURRENT and SET not in wired["url"]
    assert ran["executor"].volume == "the change"
    wired["send"](40)  # the SDK's own command, as the daemon's websocket takes it
    assert [(type(cmd).__name__, cmd.model_dump()) for cmd in sent] == [
        ("SetVolumeCmd", {"type": "set_volume", "volume": 40})]
