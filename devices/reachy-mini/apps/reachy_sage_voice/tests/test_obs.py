"""Sage runs the owner's OBS: the obs-websocket v5 client and its tools, on a fake OBS."""

import asyncio
import base64
import hashlib
import importlib.util
import json
import logging
from pathlib import Path

import pytest
from pipecat.tests.utils import SleepFrame
from test_sage_processor import TURN, FakeSession, make, reply, run, voiced
from websockets.asyncio.server import serve

from reachy_sage_voice import local, obs
from reachy_sage_voice.sage import KERNEL_TURN, Playback, _Turn

PACKAGE = Path(obs.__file__).parent
ROOT = Path(__file__).resolve().parents[5]
PASSWORD, SALT, CHALLENGE = "hunter2-obs", "c2FsdC1vYnM=", "Y2hhbGxlbmdlLW9icw=="


def b64sha(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


class FakeObs:
    """OBS's WebSocket server as obs-websocket 5 speaks it: Hello, Identify, then requests."""

    def __init__(self, password=None, scenes=("Main", "BRB"), fail=None):
        self.password, self.scenes, self.fail = password, scenes, fail
        self.requests: list[tuple[str, dict | None]] = []
        self.identified = False

    async def handle(self, ws):
        hello = {"obsWebSocketVersion": "5.5.0", "rpcVersion": 1}
        if self.password:
            hello["authentication"] = {"challenge": CHALLENGE, "salt": SALT}
        await ws.send(json.dumps({"op": 0, "d": hello}))
        identify = json.loads(await ws.recv())
        assert identify["op"] == 1 and identify["d"]["rpcVersion"] == 1
        answer = self.password and b64sha(b64sha(self.password + SALT) + CHALLENGE)
        if self.password and identify["d"].get("authentication") != answer:
            await ws.close(4009, "Authentication failed.")
            return
        self.identified = True
        await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
        async for message in ws:
            request = json.loads(message)
            assert request["op"] == 6
            kind = request["d"]["requestType"]
            self.requests.append((kind, request["d"].get("requestData")))
            ok = kind != self.fail
            response = {"requestType": kind, "requestId": request["d"]["requestId"],
                        "requestStatus": {"result": ok, "code": 100 if ok else 600}}
            if not ok:
                response["requestStatus"]["comment"] = "No source was found by the name of `Nope`."
            if kind == "GetSceneList":
                # OBS lists them bottom up, as their indexes count
                listed = [{"sceneName": name, "sceneIndex": i}
                          for i, name in enumerate(reversed(self.scenes))]
                response["responseData"] = {"currentProgramSceneName": self.scenes[0],
                                            "scenes": listed}
            await ws.send(json.dumps({"op": 7, "d": response}))


def against(fake, call):
    """Run ``call(url)`` with ``fake`` serving on a free loopback port."""
    async def main():
        async with serve(fake.handle, "127.0.0.1", 0, subprotocols=["obswebsocket.json"]) as server:
            return await call(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    return asyncio.run(main())


# --- the client -----------------------------------------------------------------


def test_with_no_password_it_lists_the_scenes_in_obs_order():
    fake = FakeObs()
    assert against(fake, lambda url: obs.Obs(url).scenes()) == ["Main", "BRB"]
    assert fake.requests == [("GetSceneList", None)]


def test_with_a_password_it_answers_the_challenge_and_never_logs_the_password(caplog):
    caplog.set_level(logging.DEBUG)
    fake = FakeObs(password=PASSWORD)
    assert against(fake, lambda url: obs.Obs(url, PASSWORD).scenes()) == ["Main", "BRB"]
    assert fake.identified
    assert PASSWORD not in caplog.text
    assert PASSWORD not in repr(obs.Obs("ws://127.0.0.1:4455", PASSWORD))


def test_a_wrong_password_is_a_clear_error():
    with pytest.raises(obs.ObsError, match=r"(?i)password|authentication"):
        against(FakeObs(password=PASSWORD), lambda url: obs.Obs(url, "wrong").scenes())


def test_a_request_obs_fails_is_an_error_with_obs_reason():
    fake = FakeObs(fail="SetInputMute")
    with pytest.raises(obs.ObsError, match="No source was found"):
        against(fake, lambda url: obs.Obs(url).request(
            "SetInputMute", {"inputName": "Nope", "inputMuted": True}))


def test_no_obs_running_is_a_clear_error():
    with pytest.raises(obs.ObsError, match=r"(?i)obs"):
        asyncio.run(obs.Obs("ws://127.0.0.1:9").scenes())


def test_the_client_refuses_any_request_not_on_its_allow_list_before_sending_it():
    fake = FakeObs()
    for kind in ("StartStream", "StopStream", "ToggleStream", "SetStreamServiceSettings",
                 "Shutdown"):
        with pytest.raises(obs.ObsError, match="not allowed"):
            against(fake, lambda url, kind=kind: obs.Obs(url).request(kind))
    assert fake.requests == []
    allowed = {"GetSceneList", "SetCurrentProgramScene", "StartRecord", "StopRecord",
               "SetInputMute"}
    assert allowed == obs.ALLOWED


def test_no_tool_can_start_or_stop_streaming():
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text()
        for kind in ("StartStream", "StopStream", "ToggleStream"):
            assert kind not in text, f"{path.name} names {kind}"
    assert not any("Stream" in kind for kind in obs.ALLOWED)


@pytest.mark.parametrize(("tool", "value", "sent"), [
    ("obs_scene", {"name": "BRB"}, ("SetCurrentProgramScene", {"sceneName": "BRB"})),
    ("obs_record", {"action": "start"}, ("StartRecord", None)),
    ("obs_record", {"action": "stop"}, ("StopRecord", None)),
    ("obs_mute", {"name": "Mic/Aux", "muted": True},
     ("SetInputMute", {"inputName": "Mic/Aux", "inputMuted": True})),
])
def test_each_tool_sends_its_one_request(tool, value, sent):
    fake = FakeObs()
    against(fake, lambda url: obs.Obs(url)(tool, value))
    assert fake.requests == [sent]


# --- the manifest -----------------------------------------------------------------


def declared(monkeypatch, env, scenes=None):
    seen = {}

    async def run(media, play_emote, moves, env, session, **kwargs):
        seen.update(session.manifest, obs=kwargs.get("obs"))

    async def listed(self):
        if scenes is None:
            raise obs.ObsError("OBS is not answering")
        return list(scenes)
    monkeypatch.setattr(local, "run", run)
    monkeypatch.setattr(obs.Obs, "scenes", listed)
    asyncio.run(local.talk(object(), env))
    return seen


def check_manifest(manifest):
    spec = importlib.util.spec_from_file_location("kernel_manifest", ROOT / "sage" / "manifest.py")
    kernel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kernel)
    return kernel.check_manifest(manifest)


def test_with_no_obs_url_the_mac_declares_no_obs_tools(monkeypatch):
    seen = declared(monkeypatch, {})
    assert seen["tools"] == [] and seen["obs"] is None


def test_with_an_obs_url_the_mac_declares_scene_record_and_mute_for_the_kernel(monkeypatch):
    seen = declared(monkeypatch, {"SAGE_OBS_URL": "ws://127.0.0.1:4455"}, scenes=["Main", "BRB"])
    tools = {tool["name"]: tool for tool in seen["tools"]}
    assert set(tools) == {"obs_scene", "obs_record", "obs_mute"}
    assert tools["obs_scene"]["inputSchema"]["properties"]["name"]["enum"] == ["Main", "BRB"]
    assert tools["obs_record"]["inputSchema"]["properties"]["action"]["enum"] == ["start", "stop"]
    assert isinstance(seen["obs"], obs.Obs)
    check_manifest({key: value for key, value in seen.items() if key != "obs"})


def test_obs_closed_at_start_still_declares_the_tools_with_any_scene_name(monkeypatch):
    seen = declared(monkeypatch, {"SAGE_OBS_URL": "ws://127.0.0.1:4455"})
    scene = next(tool for tool in seen["tools"] if tool["name"] == "obs_scene")
    assert scene["inputSchema"]["properties"]["name"] == {"type": "string", "description": scene[
        "inputSchema"]["properties"]["name"]["description"]}


# --- inside the processor -----------------------------------------------------------


class Idle(Playback):
    async def idle(self):
        pass


def obs_effect(sequence, kind="obs_scene", value=None, stale=False):
    return {"sequence": sequence, "kind": kind, "turn_id": TURN, "input": value or {"name": "BRB"},
            "stale": stale}


def performed(effect, fail=None):
    session, calls = FakeSession([{"effects": [reply(7, "Switching."), effect]}]), []

    async def call(kind, value):
        calls.append((kind, value))
        if fail:
            raise obs.ObsError(fail)
    processor = make(session, playback=Idle())
    processor._obs = call
    run(processor, [voiced("Go to the BRB scene.", 0.9), SleepFrame(0.3)])  # the owner
    return calls, [r for r in session.results if r.get("sequence") == effect["sequence"]]


def test_an_obs_effect_runs_the_tool_and_reports_done():
    calls, results = performed(obs_effect(8))
    assert calls == [("obs_scene", {"name": "BRB"})]
    assert results == [{"sequence": 8, "status": "done"}]


def test_an_obs_effect_that_fails_reports_failed_with_obs_reason():
    _, results = performed(obs_effect(8), fail="No scene was found by the name of `BRB`.")
    assert results == [{"sequence": 8, "status": "failed", "reason": "obs",
                        "text": "No scene was found by the name of `BRB`."}]


def test_a_stale_obs_effect_is_not_run():
    calls, results = performed(obs_effect(8, stale=True))
    assert calls == []
    assert results == [{"sequence": 8, "status": "failed", "reason": "stale"}]


# --- only the owner: on a stream, a guest, an alert or a video must not run OBS -----------


def checked(turn, unverified=False):
    session, calls = FakeSession(), []

    async def call(kind, value):
        calls.append(kind)
    processor = make(session, playback=Idle())
    processor._obs, processor._obs_unverified = call, unverified
    asyncio.run(processor._obs_tool(turn, obs_effect(8)))
    return calls, session.results


NOT_OWNER = [{"sequence": 8, "status": "failed", "reason": "not_owner"}]


def test_the_owners_voice_runs_obs():
    done = [{"sequence": 8, "status": "done"}]
    assert checked(_Turn("t1", speaker="owner")) == (["obs_scene"], done)


@pytest.mark.parametrize("turn", [
    _Turn("t1", speaker="guest"),
    _Turn("t1", speaker=""),  # no voiceprint enrolled: anyone's voice
    _Turn("t1", speaker="owner", moment=True),  # the TV's or the stream's own audio
    _Turn(KERNEL_TURN + "1", speaker=""),  # a turn the kernel began: nobody asked
], ids=["guest", "unverified", "moment", "kernel"])
def test_anyone_but_the_owner_is_refused(turn):
    assert checked(turn) == ([], NOT_OWNER)


def test_with_no_voiceprint_an_explicit_setting_lets_any_voice_run_obs():
    assert checked(_Turn("t1", speaker=""), unverified=True)[0] == ["obs_scene"]
    assert checked(_Turn("t1", speaker="guest"), unverified=True) == ([], NOT_OWNER)
    assert checked(_Turn("t1", moment=True), unverified=True) == ([], NOT_OWNER)


# --- the robot body ---------------------------------------------------------------


def robot_declared(monkeypatch, env, scenes=None):
    """Return the manifest and obs a Reachy's run hands its pipeline, stopping it there."""
    from test_pipeline import MOVES

    from reachy_sage_voice import pipeline

    seen = {}

    def build(*args, session, obs=None, **kwargs):
        seen.update(session.manifest, obs=obs)
        raise asyncio.CancelledError

    async def listed(self):
        if scenes is None:
            raise obs.ObsError("OBS is not answering")
        return list(scenes)
    monkeypatch.setattr(pipeline, "build", build)
    monkeypatch.setattr(obs.Obs, "scenes", listed)
    env = {"SAGE_VOICE_RESEARCH_URL": "http://127.0.0.1:9", **env}
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(pipeline.run(object(), None, MOVES, env, executor=object()))
    return seen


def test_with_no_obs_url_the_robot_declares_no_obs_tools(monkeypatch):
    seen = robot_declared(monkeypatch, {})
    assert not [tool for tool in seen["tools"] if tool["name"].startswith("obs_")]
    assert seen["obs"] is None


def test_with_an_obs_url_the_robot_declares_the_same_obs_tools_beside_its_own(monkeypatch):
    plain = robot_declared(monkeypatch, {})["tools"]
    seen = robot_declared(monkeypatch, {"SAGE_OBS_URL": "ws://127.0.0.1:4455"}, scenes=["Main"])
    assert seen["tools"] == [*plain, *obs.tools(["Main"])]
    assert isinstance(seen["obs"], obs.Obs)
    check_manifest({key: value for key, value in seen.items() if key != "obs"})
