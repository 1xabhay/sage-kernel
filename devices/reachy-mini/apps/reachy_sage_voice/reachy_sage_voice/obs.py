"""Sage runs the owner's OBS on this Mac: scenes, recording and mutes, over obs-websocket 5.

OBS 28 and later serve it (Tools, WebSocket Server Settings). ``SAGE_OBS_URL`` (e.g.
ws://127.0.0.1:4455) turns the tools on; ``SAGE_OBS_PASSWORD`` is its password, if one is set.
The stream is never Sage's to start or stop: only the requests in ``ALLOWED`` are ever sent.
"""

import asyncio
import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Mapping

import websockets
from websockets.asyncio.client import connect

#: Every request this client sends. Nothing that touches the stream, by design.
ALLOWED = frozenset({"GetSceneList", "SetCurrentProgramScene", "StartRecord", "StopRecord",
                     "SetInputMute"})
TIMEOUT_S = 5.0

logger = logging.getLogger(__name__)


class ObsError(Exception):
    """OBS could not be reached, refused, or answered that the request failed."""


def _b64sha(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def tools(scenes: list[str] | None) -> list[dict]:
    """Return the tools to declare: a scene from ``scenes`` (any name when OBS was not open)."""
    scene = {"type": "string", "description": "The scene's name in OBS."}
    if scenes:
        scene["enum"] = scenes
    return [
        {"name": "obs_scene", "description": "Switch OBS to a scene.",
         "inputSchema": {"type": "object", "required": ["name"], "properties": {"name": scene}}},
        {"name": "obs_record", "description": "Start or stop recording in OBS.",
         "inputSchema": {"type": "object", "required": ["action"],
                         "properties": {"action": {"enum": ["start", "stop"]}}}},
        {"name": "obs_mute", "description": "Mute or unmute an audio source in OBS, by its name.",
         "inputSchema": {"type": "object", "required": ["name", "muted"],
                         "properties": {"name": {"type": "string"},
                                        "muted": {"type": "boolean"}}}},
    ]


class Obs:
    """One OBS. Each request is its own connection.

    ponytail: a connection per request (~10 ms on loopback); keep one open if that is ever felt.
    """

    def __init__(self, url: str, password: str | None = None) -> None:
        """Reach OBS at ``url``, with ``password`` if OBS asks for one."""
        self.url, self._password = url, password or None

    def __repr__(self) -> str:
        """Name the URL, never the password."""
        return f"Obs({self.url!r})"

    async def request(self, kind: str, data: dict | None = None) -> dict:
        """Send one request; return OBS's responseData ({} if none), or raise ObsError."""
        if kind not in ALLOWED:
            raise ObsError(f"{kind} is not allowed")
        try:
            async with asyncio.timeout(TIMEOUT_S):
                return await self._send(kind, data)
        except TimeoutError:
            raise ObsError(f"OBS at {self.url} did not answer in {TIMEOUT_S:g} s") from None
        except websockets.ConnectionClosed as error:
            if error.rcvd and error.rcvd.code == 4009:
                raise ObsError("OBS refused the password (SAGE_OBS_PASSWORD)") from None
            raise ObsError(f"OBS closed the connection: {error}") from None
        except (OSError, websockets.InvalidURI, websockets.InvalidHandshake) as error:
            raise ObsError(f"OBS is not answering at {self.url}: {error}") from None

    async def _send(self, kind: str, data: dict | None) -> dict:
        async with connect(self.url, subprotocols=["obswebsocket.json"]) as ws:
            hello = json.loads(await ws.recv())["d"]
            identify: dict = {"rpcVersion": 1, "eventSubscriptions": 0}
            if challenge := hello.get("authentication"):
                if self._password is None:
                    raise ObsError("OBS asks for a password: set SAGE_OBS_PASSWORD")
                secret = _b64sha(self._password + challenge["salt"])
                identify["authentication"] = _b64sha(secret + challenge["challenge"])
            await ws.send(json.dumps({"op": 1, "d": identify}))
            json.loads(await ws.recv())  # Identified (op 2); a refusal closes instead
            request_id = uuid.uuid4().hex
            await ws.send(json.dumps({"op": 6, "d": {"requestType": kind, "requestId": request_id,
                                                     **({"requestData": data} if data else {})}}))
            while True:
                message = json.loads(await ws.recv())
                if message.get("op") == 7 and message["d"].get("requestId") == request_id:
                    break
        status = message["d"]["requestStatus"]
        if not status.get("result"):
            code = status.get("code")
            raise ObsError(status.get("comment") or f"OBS refused {kind} (code {code})")
        return message["d"].get("responseData") or {}

    async def scenes(self) -> list[str]:
        """Return the scene names, top to bottom as OBS shows them."""
        listed = (await self.request("GetSceneList"))["scenes"]
        return [scene["sceneName"] for scene in sorted(listed, key=lambda s: -s["sceneIndex"])]

    async def __call__(self, tool: str, value: dict) -> None:
        """Perform one declared tool with its checked input."""
        if tool == "obs_scene":
            await self.request("SetCurrentProgramScene", {"sceneName": value["name"]})
        elif tool == "obs_record":
            await self.request("StartRecord" if value["action"] == "start" else "StopRecord")
        elif tool == "obs_mute":
            await self.request("SetInputMute", {"inputName": value["name"],
                                                "inputMuted": value["muted"]})
        else:
            raise ObsError(f"no such OBS tool: {tool}")


async def from_env(env: Mapping[str, str]) -> tuple["Obs | None", list[dict]]:
    """Return the OBS ``SAGE_OBS_URL`` names and its tools, its scenes read once, now.

    (None, []) with no URL: no tools declared. Either body (``local.py``, ``pipeline.run``) uses it.
    """
    if not env.get("SAGE_OBS_URL"):
        return None, []
    obs = Obs(env["SAGE_OBS_URL"], env.get("SAGE_OBS_PASSWORD"))
    try:
        scenes = await obs.scenes()
    except ObsError as error:
        logger.warning("OBS scenes unread, any name goes: %s", error)
        scenes = None
    return obs, tools(scenes)
