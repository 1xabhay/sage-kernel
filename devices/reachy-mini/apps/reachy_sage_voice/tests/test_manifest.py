"""What a Reachy Mini declares: its moves, voice tools and body (the wire: sage_device's tests)."""

import asyncio
import json
import re
from typing import NamedTuple

from sage_device.kernel import KernelUnavailableError

from reachy_sage_voice.expressions import INTENTS
from reachy_sage_voice.manifest import EMOTIONS, manifest

# --- manifest -----------------------------------------------------------------


class Move(NamedTuple):
    duration: float
    description: str


#: A stand-in library: the real one is checked in test_vocabulary.py.
MOVES = {name: Move(2.0, f"Look {name}. Use it sparingly.") for name in EMOTIONS}
MOVES["boredom1"] = Move(15.7, "You're about to fall asleep because the conversation is boring. "
                               "Use it when no one talks to you for 2 minutes.")


def test_manifest_offers_emote_as_an_mcp_tool_over_the_declared_moves():
    m = manifest(MOVES)
    assert m["senses"] == ["speech"]
    emote = m["tools"][0]
    assert emote["name"] == "emote"
    assert emote["inputSchema"]["type"] == "object"
    assert emote["inputSchema"]["required"] == ["name"]
    assert emote["inputSchema"]["properties"]["name"]["enum"] == list(INTENTS)  # never clips
    # The feelings the kernel's examples name, and the one of its listening move.
    assert {"happy", "curious", "calming", "attentive"} <= set(INTENTS)
    assert len(EMOTIONS) == len(set(EMOTIONS)) and "cheerful1" in EMOTIONS
    assert emote["interruptible"] is True
    assert re.fullmatch(r"[a-z][a-z0-9_]{0,63}", emote["name"])


def test_it_declares_no_silence_teaching_moves_and_takes_the_kernels_reply_length():
    m = manifest(MOVES)
    assert "moves" not in m and "output" not in m  # speech, at the kernel's 160 characters


def test_a_feeling_with_no_clip_on_this_body_is_not_offered():
    few = {name: MOVES[name] for name in ("cheerful1", "yes1")}
    enum = manifest(few)["tools"][0]["inputSchema"]["properties"]["name"]["enum"]
    assert enum == ["yes", "cheerful"]


def test_max_s_fits_the_longest_declared_move_with_a_second_to_spare():
    assert manifest(MOVES)["tools"][0]["max_s"] == 17  # ceil(15.7) + 1
    short = {name: MOVES[name] for name in ("cheerful1", "yes1")}
    assert manifest(short)["tools"][0]["max_s"] == 3  # ceil(2.0) + 1


def test_the_prompt_carries_feelings_not_clips_or_a_line_on_each():
    """The 59 clip names and descriptions were most of the system prompt (journal 11-20)."""
    tool = manifest(MOVES)["tools"][0]
    told = json.dumps(tool)
    assert "description" not in tool["inputSchema"]["properties"]["name"]
    assert not any(clip in told for clip in EMOTIONS) and len(told) < 700


def test_the_schema_stays_in_the_subset_the_kernel_and_ollama_check():
    """Use enum, which the kernel validates and reads to keep labels unspoken.

    The kernel's checker ignores oneOf/const, so an oneOf vocabulary would let any
    name through. Ollama's format grammar takes enum. Descriptions are plain text.
    """
    name = manifest(MOVES)["tools"][0]["inputSchema"]["properties"]["name"]
    assert set(name) == {"type", "enum"} and name["type"] == "string"
    assert json.loads(json.dumps(manifest(MOVES))) == manifest(MOVES)


def test_a_body_that_moves_declares_its_parts_and_body_plan():
    from reachy_sage_voice.skills import BODY_PLAN

    assert "body" not in manifest(MOVES)
    assert "body_plan" not in [t["name"] for t in manifest(MOVES)["tools"]]
    declared = manifest(MOVES, body=True)
    body = declared["body"]
    assert isinstance(body, str) and len(body) <= 300  # protocol §2
    assert all(part in body for part in ("head", "rotat", "antennas", "speaker", "microphones"))
    assert "camera" in body and "cannot see" in body  # it finds faces; it never sees for the model
    assert declared["tools"][-1] == BODY_PLAN


def test_a_body_with_sight_declares_vision_and_says_what_it_sees_and_what_it_does_not():
    """Else the kernel tells the model it cannot see, beside what the camera saw."""
    off, on = manifest(MOVES, body=True), manifest(MOVES, body=True, sight=True)
    assert off["senses"] == ["speech"] and on["senses"] == ["speech", "vision"]
    body = on["body"]
    assert len(body) <= 300 and "cannot see" not in body  # protocol §2
    assert "when asked" in body and "never who" in body  # words on ask; people only "a person"
    # Nothing else differs but the camera's sentence.
    assert {**on, "senses": off["senses"], "body": off["body"], "parts": off["parts"]} == off
    assert manifest(MOVES, sight=True)["senses"] == ["speech", "vision"]


def test_body_and_body_plan_cost_under_450_tokens_of_the_kernels_3600():
    """The kernel's budget test counts chars/4; a tool reads `name: description Input: schema`.

    450, was 250: the schema generated from skills.py has one step shape per kind of skill
    (~416 tokens, was ~224), so the kernel and its constrained decoding take what parse takes.
    """
    from reachy_sage_voice.skills import BODY_PLAN

    schema = json.dumps(BODY_PLAN["inputSchema"])
    tool = f"{BODY_PLAN['name']}: {BODY_PLAN['description']} Input: {schema}"
    assert (len(manifest(MOVES, body=True)["body"]) + len(tool)) / 4 < 450
    for part in ("Watch:", "Head:", "Rotate:", "Hear:"):  # by component, so the model can compose
        assert part in BODY_PLAN["description"]


def test_a_presence_send_never_takes_the_voice_down():
    from reachy_sage_voice.pipeline import report_presence

    class Down:
        async def presence(self, state, confidence):
            raise KernelUnavailableError("refused")
    asyncio.run(report_presence(Down(), {"kind": "presence", "state": "seen",
                                         "confidence": 1.0}))


def test_a_body_that_moves_lists_the_parts_every_reachy_mini_has():
    """The kernel says these sentences itself, so each is true of a Lite and a Wireless (§41).

    No Wi-Fi and no motion sensor: the Lite has neither, and nothing here knows which it is on.
    """
    assert "parts" not in manifest(MOVES)
    parts = {p["name"]: p for p in manifest(MOVES, body=True)["parts"]}
    assert set(parts) == {"camera", "microphones", "speaker", "antennas", "head", "motors"}
    for part in parts.values():
        assert set(part) - {"off"} == {"name", "words", "say"}
        assert 0 < len(part["say"]) <= 160
    assert "can't see pictures" in parts["camera"]["say"]


def test_with_sight_the_camera_s_sentence_no_longer_says_it_cannot_see():
    parts = {p["name"]: p for p in manifest(MOVES, body=True, sight=True)["parts"]}
    assert "can't" not in parts["camera"]["say"]
    assert "who" in parts["camera"]["say"]  # never who a person is


def test_no_part_it_cannot_switch_off_is_ever_said_to_be_off():
    """Asked to, the model said "Okay, cameras are off", and nothing was (§42)."""
    from reachy_sage_voice.local import MANIFEST

    robot = {p["name"]: p.get("off", "") for p in manifest(MOVES, body=True)["parts"]}
    mac = {p["name"]: p.get("off", "") for p in MANIFEST["parts"]}
    assert all("can't" in robot[n] for n in ("camera", "microphones", "speaker", "motors"))
    assert set(mac) == {"microphone", "speaker"}
    assert all("can't" in said and len(said) <= 160 for said in mac.values())
    assert "Stop" in mac["microphone"]  # what does stop it, in this body's own words
