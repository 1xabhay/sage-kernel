"""Move the conversation between bodies by voice: "move to the robot", "come back to the laptop" (preregistered §51).

Fixed code, no model: a whole line that asks for a move and names a body by a word its manifest lists (`called`).
The kernel (`Kernel._move`) keeps the one body the conversation is on; this module holds what is pure: the match,
the two sentences, and the turn the target speaks its sentence in.
"""

import re
from dataclasses import replace

from sage.policy import OPENER, Companion, Refused, Row, Turn, _plain, focus

REACH_S = 10.0  # a body whose last poll for effects ended longer ago than this cannot be moved to
# The whole line, after `policy.OPENER` ("Sage,", "okay"): never a line that only has the words in it.
# ponytail: English, and these verbs only; "I want to move to the robot" is the model's. Widen it from heard lines.
LINE = ("(?:(?:can|could|will|would) you )?(?:please )?(?:move|go|come|switch|hop|jump)(?: back| over)? "
        "(?:to|onto|on to) (?:the |my |your )?(NAME)(?: please| now)*")
# The target's turn is the kernel's own, as a greeting is: this note stands where the person's line would.
NOTE = "[The person asked you to go on talking from this body. You told them you are on it now.]"


def names(manifests: dict) -> dict[str, str]:
    """{word: device} for every word exactly one body says it is called: a word two bodies share names neither."""
    listed = [(word, device) for device, declared in manifests.items() for word in declared.get("called", ())]
    words = [word for word, _ in listed]
    return {word: device for word, device in listed if words.count(word) == 1}


def move_to(line: str, called: dict[str, str]) -> str:
    """The device a line asks to move to, "" for any other line."""
    if not called:
        return ""
    plain = OPENER.sub("", " ".join(re.sub(r"[^\w\s'-]", " ", _plain(line)).split()), count=1)
    asked = re.fullmatch(LINE.replace("NAME", "|".join(sorted(map(re.escape, called), key=len, reverse=True))), plain)
    return called[asked[1]] if asked else ""


def arrived(declared: dict) -> str:
    """What the target says once the conversation is on it, by the first name it lists."""
    return f"I'm on the {declared['called'][0]} now."


def unreachable(declared: dict) -> str:
    """What the asking body says when the target has stopped polling."""
    return f"I can't reach the {declared['called'][0]}."


def start(state: Companion, device: str, turn_id: str, source: str, line: str, when: str = ""):
    """The kernel's own turn on `device`, in which it says `arrived`: journaled as a proactive turn whose reason
    is the move, with the line that asked and the body that heard it."""
    state = focus(state, device)
    if state.turn.status in ("active", "unknown"):
        raise Refused("busy", "The body to move to is in a turn. Retry the same turn_id shortly.")
    return replace(state, turn=Turn(turn_id, device, "active", NOTE, input={"when": when} if when else {})), (
        Row("proactive", "kernel", turn_id, {"reason": "move", "device": device, "text": NOTE, "from": source,
                                             "line": line}),)
