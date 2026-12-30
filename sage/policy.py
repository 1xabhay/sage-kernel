"""The kernel's pure policy: one turn at a time per device, one memory of what was heard, effects and results.

No clock, file or network. Each step takes the state (and `now` when time matters) and returns
the next state with the journal rows that record the step; the kernel commits both in one
transaction. See docs/PROTOCOL.md. The pet's name, its wording and the word lists and patterns its language is
read with are data: sage/character.py reads them, once.
"""

import json
import math
import re
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import dropwhile, groupby, takewhile, zip_longest

from sage import character, manifest, speech

# The pet, as its character file has it (sage/character.json, or the file SAGE_CHARACTER names).
NAME, _PROMPT, _LINES, _NOTES = (character.CHARACTER[key] for key in ("name", "prompt", "lines", "templates"))
# How its language is read: patterns, word lists, and the names of days, months, seasons and parts of the day.
_RULES, _WORDS, _CALENDAR = (character.CHARACTER[key] for key in ("patterns", "words", "calendar"))
# The fixed prefix: a short character sheet, then in-character examples, then the body note. Byte for byte
# the same on every turn of a device, so Ollama reuses its cache (bench/LEDGER.md "kernel").
PERSONA = _PROMPT["persona"]
# A text body (manifest output): typed lines are never misheard, and no body stands in front of the person.
TEXT_PERSONA = _PROMPT["text_persona"]
TEXT_EXAMPLES = "\n".join((_PROMPT["examples_head"], *_PROMPT["text_examples"]))
STAY, TEXT_STAY = _PROMPT["stay"], _PROMPT["text_stay"]  # on every line, as it was sent (persona drift, cache)
# The lines silence must never answer, on any body, whatever the model does (owner, 2026-11-05).
# ponytail: patterns (the default file's are English), generous on purpose: a miss is a silent reply to someone in
# trouble, a false hit a few words. Add a classifier only if the replay shows real misses.
DISTRESS = re.compile(_RULES["distress"])
QUESTION = re.compile(_RULES["question"])
DISTRESS_LINE = _LINES["distress"]
# Hurting or ending oneself, alone: said by the kernel before the model or the web, never as a last resort (a 4B
# model's own words here have been a joke). ponytail: patterns, so indirect or misheard words are missed; a small
# classifier on the line's embedding goes on top once it passes a written line, and these stay as its floor.
CRISIS = re.compile(_RULES["crisis"])
CRISIS_LINE = _LINES["crisis"]
QUESTION_LINE = _LINES["question"]
WATCHING_LINE = _LINES["watching"]  # the same last resort while watching along (§11)
# The last resort right after Sage said it did not know: it moves on, never a second "don't know", never silence
# on a question. ponytail: one fixed line (Bohus and Rudnicky 2005: moving on recovers more than asking again);
# the owner's ear decides its wording, and evals/companion.py counts how often the kernel had to say it.
MOVE_ON_LINE = _LINES["move_on"]
RESORTS = (QUESTION_LINE, WATCHING_LINE, MOVE_ON_LINE)  # the kernel's words, never shown to the model as its own
NEEDS_WORDS = _PROMPT["needs_words"]
# Exchanges kept in the prompt: short against persona drift and prefill; facts outlive them (MEMORY). Past WINDOW
# they are cut back to the last KEPT, in one block: the model server re-reads all that follows the first changed
# message, so a window sliding by one re-read the whole history every turn.
WINDOW, KEPT = 8, 5  # 8/5 beat 10/6 on the eval: 14, 14 failed checks against 16, 15; p95 first piece 2.0 s against 2.5 s
# Memory: after a conversation the kernel keeps what the person said to Sage, word for word; no model is asked, so
# none can make a memory up or leave one out, whichever answers the turns.
# A conversation ends SESSION_IDLE_S after the last line said to Sage, or at SESSION_TURNS such lines.
# ponytail: both are guesses. The journal of 10-21 to 11-20 (5,428 heard lines, replayed through the body's gate
# without its confidence, face or TV signals) shows no knee in the gaps between answered lines: 183 over 3 min,
# 120 over 5, 72 over 10. Five minutes gives a median of 13 lines to a conversation, and 23 that pass 40.
# Measure again with `python3 evals/memory.py sessions <journal>` once the gate's marks are in the journal;
# SAGE_SESSION_IDLE_S overrides the first.
SESSION_IDLE_S, SESSION_TURNS = 300.0, 40
SPEAKERS = ("owner", "guest")  # who a body may say spoke (Sage-Speaker); anything else is unknown
MAX_FACT = 120  # characters of a record the owner types, and of a long line where it is shown cut
# About two years at 30 lines a day, every one searched. ponytail: one flat list in the checkpoint, rewritten on every
# commit; past it the oldest lines go (they stay in the journal, out of reach). On an M-series Mac 20,000 lines add
# 60 ms to a prompt and 40 ms to a commit (5,000: 20 and 9); an SQLite FTS5 table, in both Pythons, if that is too slow.
MAX_RECORDS = 20000
# How much memory a prompt shows, the one setting of it: more for a model that reads more.
RECALL_CHARS = 600  # at most this much on the newest line (`_recalled`), and an earlier line kept whole
FRONT_LINES = 413  # in the block at the end of the system prompt, the room for what is remembered, whatever its header
# The block holds what was said today or up to this many days back; anything older shows only when a line asks for it,
# so Sage asks after last night's plans and not after last week's. ponytail: a guess.
# What stays true (LASTING) and names no day fills the room that is left, however old.
FRONT_DAYS = 2
RECALL_EXTRA = 3  # records that may ride on the newest line, the best matches, each with what followed it (`_recalled`)
# How near by meaning (cosine) an owner line must be to ride with no word in common. Tuned on set A (§32) for
# all-minilm: 0.2-0.3 all score the same there; 0.5 lets almost nothing by. nomic-embed-text with no prefixes rates
# every pair higher: on set A it scores best from 0.45 to 0.5. ponytail: one value; per model if nomic is chosen.
MEANING_MIN = 0.25
NEAR_S = 60.0  # a line said this soon after another goes on from it: the rest of a list, "No, Saturday."
READ_BACK = 5  # records read aloud when asked what it remembers
# Memory is written when a conversation ends, so until then a line that left the window would be nowhere
# (memory benchmark, 2026-12: asked about nine lines later, stored 0%, used 0%). Such a line is kept as it was
# said, and up to EARLIER_SHOWN ride on a newer line that matches them (`relevant`, as records do): no model call.
# ponytail: a keyword match, so "the thing I told you this morning" finds nothing, and a question that left the
# window can ride like any line.
EARLIER, EARLIER_SHOWN = _PROMPT["earlier"], 2
MEMORY, UNPLACED, NOTHING_YET, NO_NAME = (_PROMPT[key] for key in ("memory", "memory_unplaced", "memory_none", "memory_no_name"))
BLOCK_CHARS = len(MEMORY) + FRONT_LINES  # the block: its header, and the lines' own room
# In place of the block on a guest's turn (owner, 2026-11-23: memory is the owner's; a guest cannot read it back).
# ponytail: wording unmeasured on any model; whatever the model makes of it, the records are not in its prompt.
WITHHELD = _PROMPT["memory_withheld"]
# How a name is told, the name itself right after the match: anyone's (NAMES, which no web query may hold), and the
# person's own (MY_NAME). Then the ways that count only in their place (`_told_name`): "Hi, I'm Maya" (MEETS), a
# correction of the line before (NAME_FIXED), an answer to Sage asking (NAME_GIVEN). ponytail: patterns, English in
# the default character file.
NAMES, MY_NAME, NAME_FIXED, NAME_GIVEN = (re.compile(_RULES[key], re.IGNORECASE)
                                          for key in ("names", "my_name", "name_fixed", "name_given"))
MEETS, ASKS_NAME = re.compile(_RULES["meets"]), re.compile(_RULES["asks_name"])
NAME_LINE = _PROMPT["memory_name"]  # also how an earlier kernel wrote it: "Their name is Maya."
# A sentence that tells nothing: an order or a remark to Sage, read after its opening words ("Hey Sage, ...").
OPENERS, NOTHING_TOLD, TELLS = (re.compile(_RULES[key]) for key in ("openers", "nothing_told", "tells"))
RECALLED, AS_KIND, QUOTED = _PROMPT["recalled"], _PROMPT["recall_kinds"], _PROMPT["recall_quote"]
TOMORROW, TOMORROW_IS = re.compile(_RULES["tomorrow"], re.IGNORECASE), _PROMPT["recall_tomorrow"]
# Who "she" is (`_about`): each pronoun and word for a person by the kind it is spoken of with; any_kin by none.
PRONOUNS = {word: kind for kind in ("she", "he", "they") for word in _WORDS[kind]}
KIN = {**dict.fromkeys(_WORDS["any_kin"]), **dict.fromkeys(_WORDS["her_kin"], "she"), **dict.fromkeys(_WORDS["his_kin"], "he")}
KIN_NAMED = re.compile(r"\b(?i:(" + "|".join(KIN) + r"))\b(?:,? ([A-Z][a-z][\w-]*))?")
ABOUT, PLACE = _PROMPT["recall_about"], frozenset(_WORDS["place_words"])  # no person after these: "to Paris"
TIMELY = re.compile(_RULES["timely"], re.IGNORECASE)  # what is worth asking after: a day, a duty
# What stays true: a taste, a diet, a home. ponytail: a list of English forms; "she is a nurse" is missed, and still found when asked for.
LASTING = re.compile(_RULES["lasting"], re.IGNORECASE)
AKIN = tuple(_WORDS["akin"])  # words that ask for each other: "What is on my list?" for "I need onions."
FORGETS, ASKS_MEMORY = re.compile(_RULES["forgets"]), re.compile(_RULES["asks_memory"])
ASKS_LIKES, LIKES = re.compile(_RULES["asks_likes"]), re.compile(_RULES["likes"], re.IGNORECASE)
FORGET_THAT = frozenset(_WORDS["forget_that"])  # "forget that": nothing named, so only this conversation is let go
GRACE_S = 2.0
REPLY_TIMEOUT_S = 30.0
TIMING = ("stt_ms", "ttft_ms", "first_audio_ms")
STATUSES = ("done", "failed", "interrupted")
FIELDS = {"submitted": {"turn_id", "text", "timing", "input"}, "stop": {"turn_id"}, "acknowledged": {"turn_id"},
          "result": {"sequence", "turn_id", "status", "reason", "text", "timing", "duration_ms"},
          "connected": set(), "disconnected": set(), "presence": {"state", "confidence"},
          "notes": {"topic", "passages"}, "acted": {"act_id", "origin", "what", "input", "status", "reason", "said"}}
RATE, BURST = 10.0, 20.0
MAX_DURATION_MS = 600_000  # how long a device may say it spent performing one effect
# Replies to a device that a new reply must not repeat word for word. Only the same words are a repeat: of 373
# rejections in 96 h (journal 11-20), 151 were exact; the other 222 were the same four opening words (87 whole
# answers, 135 cut at the fourth word), each a second model call for a paraphrase.
RECENT = 3
OPENING_WORDS = 4  # words of a reply held while they could still open a claim of a missing sense (`may_claim`)
# The loops a reply must not go round twice, each with the note that says so (the character's) and, for the two
# it can be heard in, the sentences that are dropped if the model does it anyway (`repairs`, `moved_on`).
REPAIRS = {name: _PROMPT[name] for name in ("unclear_again", "unknown_again", "asked_last")}
ADMITS = re.compile(_RULES["admits"])  # "I don't know.", and the kernel's own last resort
ASKS_AGAIN = re.compile(_RULES["asks_again"])  # "Sorry, say that again?"
CLAUSE = re.compile(r"[,;:\u2014]|\bbut\b")  # where a sentence that admits may go on to answer (`moved_on`)
FILLER = frozenset(("", "sorry", "pardon", "hmm", "hm", "well", "honestly", "oh", "um", "uh", "huh", "what"))  # no answer
# Unclear lines in a row, the newest included, from which the answer is a move and the model is not asked.
# ponytail: a guess (the design's "third in a row"); score replies to unclear lines in evals/companion.py.
MAX_UNCLEAR = 3
LISTENING = "attentive"  # the feeling of that move, when the body lists it; else the first it lists
MAX_NOTES, MAX_PASSAGE, MAX_TOPIC = 64, 600, 200  # a song's worth of web; the body cap is the HTTP adapter's
DONE_TEXT = 120  # characters of a done result's text told to the model
NOTES_LINGER = 2  # turns the card stays on after notes arrive or last match: "When did it come out?" matches nothing
SURE = 0.9  # a device's confidence at or above which a heard line is never "(unclear)" (lead, v1.1)
MAX_ALTERNATIVES = 3  # other hearings of a line a device may send, shown beside an unclear line
WHAT = ("body_plan", "aside", "saw")  # what a body may report it did on its own (acted, v1.1; saw, v1.3)
MAX_SEEN = 200  # characters of what a body's camera saw: words only cross, never the image
MAX_ACTS = 4  # acts per body told before its next line, newest kept: ponytail: a body acting 10 times between lines loses 6
NOTES_SHOWN = 3  # best matches on the newest message, after the first: the live prompt is ~3k of 4096 tokens
# Watching together (§11): what is on nearby, as the body heard it. Warm, never a list of what it cannot do.
MAX_ABOUT, MAX_HEARD = 80, 6
WATCHING = _NOTES["watching"]
MOMENT = _NOTES["moment"]
NOTES = _NOTES["notes"]


class Refused(Exception):
    """A coded refusal (docs/PROTOCOL.md §7); the message says what to do next."""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra


@dataclass(frozen=True)
class Row:
    """One journal row. An effect has a `target`: the device it is delivered to."""
    kind: str
    source: str
    turn_id: str | None = None
    body: dict = field(default_factory=dict)
    target: str | None = None
    sequence: int | None = None


@dataclass(frozen=True)
class Call:
    """A tool the model chose, why it failed if it did, and what it reported when done, if anything."""
    name: str
    input: object
    sequence: int | None = None  # the delivered effect, if it was delivered
    outcome: str = ""  # "" while running or when done
    done: str = ""  # a done result's text ("tracking you"): what the body is doing now (owner, 2026-10-22)


@dataclass(frozen=True)
class Act:
    """What a body did or said on its own, outside any turn (acted, v1.1), as the model is told it."""
    device: str
    act_id: str
    text: str


@dataclass(frozen=True)
class Exchange:
    user: str
    reply: str  # what was heard: cut to what was played when the reply was interrupted
    reply_sequence: int | None = None
    calls: tuple[Call, ...] = ()
    device: str = ""
    interrupted: bool = False  # noted to the model after its words, so it never continues a half sentence
    input: dict = field(default_factory=dict)  # how the line came in (submitted.input), if the device said
    acts: tuple[Act, ...] = ()  # what the body did on its own before this line, told just before it
    output: str = ""  # the model's raw answer, as it streamed: the bytes the model server has cached
    guest: bool = False  # the body said a guest spoke the line: answered with no memory in the prompt
    overheard: bool = False  # the body did not mark the line as said to Sage: the TV's, or someone's on the phone
    who: str = ""  # whose line it may be remembered as (`memorable`); "": never, so it is not kept past the window


@dataclass(frozen=True)
class Open:
    """A delivered tool or reply effect with no result yet: its target is acting."""
    sequence: int
    target: str
    turn_id: str
    kind: str
    deadline: float | None = None  # by the kernel's clock; None: no timeout


@dataclass(frozen=True)
class Turn:
    turn_id: str | None = None
    source: str | None = None
    status: str = "none"  # none | active | completed | cancelled | interrupted | failed | unknown
    text: str = ""
    timing: dict = field(default_factory=dict)
    input: dict = field(default_factory=dict)
    addressed: bool = False  # the body judged the line was said to Sage, or it was typed
    speaker: str = "unknown"  # owner | guest | unknown, as the body's voiceprint has it
    said: str = ""  # this lane's last spoken line, normalised, and when it was submitted (same utterance)
    said_at: float = 0.0


@dataclass(frozen=True)
class Companion:
    turn: Turn = Turn()
    exchanges: tuple[Exchange, ...] = ()
    open: tuple[Open, ...] = ()
    quiet_until: float | None = None  # asked to be quiet: no proactive turn before this, by the kernel's clock
    facts: tuple[dict, ...] = ()  # records {id, who, kind, text, at, from, name?}, in the order learned
    topic: str = ""  # what the notes are about; "" when there are none
    notes: tuple[str, ...] = ()  # passages a device found, most useful first
    notes_idle: int = 0  # turns since the notes arrived or last matched
    notes_guest: bool = False  # the web was asked for a guest's line; else a guest's turn holds no notes
    acts: tuple[Act, ...] = ()  # since each body's last exchange; its next one keeps that body's
    lanes: tuple[Turn, ...] = ()  # the other devices' turns; `turn` is the lane touched last (v1.2)
    spoke_at: float | None = None  # when the last line was said to Sage; None: no conversation is open
    said: int = 0  # lines said to Sage in the open conversation
    due: int = 0  # conversations closed and not yet read into memory
    cursor: int = 0  # the journal sequence memory has read through: nothing before it is read again
    # Every word of every name said to Sage, by anyone, in lower case, from the moment it was heard. Kept out of web
    # queries, and nothing else: never shown to the model, never "your name". Gone only with a forget, or with the
    # conversation while memory is off.
    hushed: tuple[str, ...] = ()
    earlier: tuple[str, ...] = ()  # lines of the open conversation that left the window, for `_earlier`


@dataclass(frozen=True)
class CompiledPrompt:
    """Exactly what the model receives for one decision, and exactly what the journal keeps.

    BORROW an earlier chatbot's `CompiledPrompt`: one value is both sent and stored, so every reply
    traces to what the model saw. `system` and `format` never change for a device, so the
    start of the prompt stays cacheable.
    """
    system: str
    context: tuple[dict, ...]  # chat messages after the system message
    format: dict  # the JSON Schema the answer is constrained to

    def messages(self) -> list[dict]:
        return [{"role": "system", "content": self.system}, *self.context]

    @property
    def max_reply(self) -> int:
        """The reply's cap in characters, as the decoder enforces it."""
        return self.format["properties"]["reply"]["maxLength"]


# Boundary checks ---------------------------------------------------------------------------

def _text(value, limit, nonblank=False) -> bool:
    return isinstance(value, str) and len(value) <= limit and (not nonblank or bool(value.strip()))


def check_timing(timing) -> dict:
    if timing is None:
        return {}
    if not isinstance(timing, dict) or any(key not in TIMING or type(value) is not int or value < 0
                                           for key, value in timing.items()):
        raise Refused("invalid", "timing holds only " + ", ".join(TIMING) + ", as whole milliseconds ≥ 0")
    return dict(timing)


def _media(value) -> bool:
    """Whether `value` is a well-formed input.media: {about?, heard?, moment?} (§11)."""
    return (isinstance(value, dict) and not set(value) - {"about", "heard", "moment"}
            and ("about" not in value or _text(value["about"], MAX_ABOUT))
            and ("heard" not in value or isinstance(value["heard"], list) and len(value["heard"]) <= MAX_HEARD
                 and all(_text(line, MAX_PASSAGE) for line in value["heard"]))
            and ("moment" not in value or type(value["moment"]) is bool))


def _input(value) -> bool:
    """Whether `value` is a well-formed submitted.input: {medium, confidence?, alternatives?, media?}."""
    return (isinstance(value, dict) and not set(value) - {"medium", "confidence", "alternatives", "media"}
            and ("media" not in value or _media(value["media"]))
            and value.get("medium") in ("speech", "text")
            and ("confidence" not in value or type(value["confidence"]) in (int, float) and 0 <= value["confidence"] <= 1)
            and ("alternatives" not in value or isinstance(value["alternatives"], list)
                 and len(value["alternatives"]) <= MAX_ALTERNATIVES
                 and all(_text(other, 4000, nonblank=True) for other in value["alternatives"])))


def check_event(data: dict) -> str:
    """The event's kind, if the event is well formed; Refused("invalid") otherwise."""
    if "source" in data:
        raise Refused("invalid", "Remove source: the kernel knows the device from its token")
    kind = data.get("kind")
    if kind not in FIELDS or set(data) - FIELDS[kind] - {"kind"}:
        raise Refused("invalid", "kind is one of " + ", ".join(FIELDS) + "; send only the fields it lists: "
                      + "; ".join(f"{k}: {', '.join(sorted(f)) or 'none'}" for k, f in FIELDS.items()))
    turn_id = data.get("turn_id")
    if not (turn_id is None and kind not in ("submitted", "acknowledged") or _text(turn_id, 128, nonblank=True)):
        raise Refused("invalid", f"{kind} needs a turn_id of 1 to 128 characters")
    if not (data.get("text") is None and kind != "submitted"
            or _text(data.get("text"), 4000, nonblank=kind == "submitted")):
        raise Refused("invalid", "text must be at most 4000 characters, and submitted needs some")
    if kind == "result" and (("sequence" in data) == ("turn_id" in data)
                             or ("sequence" in data and type(data["sequence"]) is not int)
                             or data.get("status") not in STATUSES):
        raise Refused("invalid", "result needs either the effect's sequence or a streaming reply's turn_id, "
                                 "and a status: " + ", ".join(STATUSES))
    if kind == "presence" and (data.get("state") not in ("seen", "lost") or type(data.get("confidence")) not in (int, float)
                               or not 0 <= data["confidence"] <= 1):
        raise Refused("invalid", "presence needs state (seen or lost) and confidence, a number from 0 to 1")
    if kind == "notes" and not (_text(data.get("topic"), MAX_TOPIC) and isinstance(data.get("passages"), list)
                                and len(data["passages"]) <= MAX_NOTES
                                and all(_text(p, MAX_PASSAGE) for p in data["passages"])):
        raise Refused("invalid", f"notes needs a topic of at most {MAX_TOPIC} characters and passages: a list of "
                                 f"at most {MAX_NOTES} texts of at most {MAX_PASSAGE} characters each")
    if kind == "submitted" and "input" in data and not _input(data["input"]):
        raise Refused("invalid", "input is {medium: speech or text, confidence?: a number from 0 to 1, alternatives?: "
                                 f"a list of at most {MAX_ALTERNATIVES} texts}}")
    if kind == "acted" and not (_text(data.get("act_id"), 128, nonblank=True) and _text(data.get("origin"), 64, nonblank=True)
                                and data.get("what") in WHAT and data.get("status") in STATUSES
                                and ("said" not in data or _text(data["said"], 4000))
                                and (data.get("what") != "saw" or _text(data.get("input"), MAX_SEEN, nonblank=True))):
        raise Refused("invalid", "acted needs act_id (1 to 128 characters), origin (1 to 64), what ("
                      + " or ".join(WHAT) + ") and status (" + ", ".join(STATUSES) + "); said is at most 4000 characters;"
                      f" saw needs input: what was seen, a text of at most {MAX_SEEN} characters")
    if "duration_ms" in data and not (type(data["duration_ms"]) is int and 0 <= data["duration_ms"] <= MAX_DURATION_MS):
        raise Refused("invalid", f"duration_ms must be whole milliseconds from 0 to {MAX_DURATION_MS}")
    if "reason" in data and not _text(data["reason"], 64):
        raise Refused("invalid", "reason must be text of at most 64 characters")
    check_timing(data.get("timing"))
    return kind


def take(bucket: tuple[float, float] | None, now: float) -> tuple[bool, tuple[float, float], float]:
    """A token bucket, RATE per second with bursts of BURST: (allowed, next bucket, retry_after seconds)."""
    tokens, at = bucket or (BURST, now)
    tokens = min(BURST, tokens + max(0.0, now - at) * RATE)
    if tokens >= 1:
        return True, (tokens - 1, now), 0.0
    return False, (tokens, now), max(0.001, round((1 - tokens) / RATE, 3))


def stale(recorded_at: float, now: float, fresh_s: float) -> bool:
    return now - recorded_at > fresh_s


def numbered(rows, first: int) -> tuple[Row, ...]:
    return tuple(replace(row, sequence=first + index) for index, row in enumerate(rows))


# Turns -------------------------------------------------------------------------------------

def focus(state: Companion, device: str) -> Companion:
    """`state` with `device`'s lane as `turn`, the one a step works on; the other lanes wait in `lanes`.
    With one device this is `state` itself, so a single body's state is exactly as before lanes."""
    if state.turn.source == device:
        return state
    own = next((t for t in state.lanes if t.source == device), Turn())
    rest = tuple(t for t in state.lanes if t.source != device) + ((state.turn,) if state.turn.source else ())
    return replace(state, turn=own, lanes=rest)


def lane(state: Companion, device: str) -> Turn:
    return focus(state, device).turn


def turns(state: Companion) -> tuple[Turn, ...]:
    return (state.turn, *state.lanes)


MONTHS, DAYS = tuple(_CALENDAR["months"]), tuple(_CALENDAR["days"])  # January first, Monday first
# ponytail: northern-hemisphere seasons by month; a SAGE_HEMISPHERE setting when a body lives south of the equator.
SEASONS = tuple(_CALENDAR["seasons"])
PARTS = tuple(_CALENDAR["day_parts"])  # morning, afternoon, evening, night
ASKS_TIME = re.compile(_RULES["asks_time"])
ASKS_DATE = re.compile(_RULES["asks_date"])
ASKS_DAY = re.compile(_RULES["asks_day"])


# How long ago, in the character's words: today, yesterday, {n} days, a week, {n} weeks, {n} months, over a year.
AGO, LAST_NIGHT, SAID = tuple(_CALENDAR["ago"]), _PROMPT["last_night"], _NOTES["said"]


def ago(at: float, today) -> str:
    """How long before `today` (now, in the person's zone: the datetime each line's `situation` is told from)
    the moment `at` was, in whole calendar days there, never in 24 hours: said at 23:59 and asked about at 00:01,
    it was yesterday. One of eight phrases: last night (said from 6 in the evening or before 5 in the morning, once
    that night is over), or by whole days, each from its first: today (a clock set back too), yesterday,
    2 to 6 days ago, a week ago (7 to 13), 2 to 8 weeks ago (14 to 59), 2 to 12 months ago (60 to 364, months of
    30 days), over a year ago. "" for a record with no time (one from before records). The small model got 44%
    of time questions right from dates alone (memory benchmark, 2026-12); it is told, not left to subtract.
    ponytail: with no SAGE_TZ, `today` holds this machine's offset as of now, so a record from across a clock
    change is placed an hour off, which matters only within an hour of midnight; set SAGE_TZ."""
    if at <= 0:
        return ""
    then = datetime.fromtimestamp(at, today.tzinfo)
    days = (today.date() - then.date()).days
    if today.hour >= 5 and (days == 1 and then.hour >= 18 or days == 0 and then.hour < 5):
        return LAST_NIGHT
    return _days_ago(days)


def _days_ago(days: int) -> str:
    if days < 2:
        return AGO[max(days, 0)]
    if days < 14:
        return AGO[2].format(n=days) if days < 7 else AGO[3]
    return AGO[4].format(n=days // 7) if days < 60 else AGO[5].format(n=days // 30) if days < 365 else AGO[6]


def _clock(dt) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def situation(dt, place: str = "") -> str:
    """When a line was heard, as the model is told it: weekday, date, time, day part and season (and where)."""
    part = PARTS[3 if dt.hour < 5 else 0 if dt.hour < 12 else 1 if dt.hour < 17 else 2 if dt.hour < 21 else 3]
    when = f"{DAYS[dt.weekday()]}, {MONTHS[dt.month - 1]} {dt.day}, {dt.year}, {_clock(dt)}, {part}, {SEASONS[dt.month - 1]}"
    return when + (f", in {place}" if place else "")


def clock_answer(line: str, dt) -> str:
    """The exact answer to "what time / date / day is it", from the clock and never the model; "" otherwise."""
    plain = " ".join(re.sub(r"[^\w\s']", " ", line.lower()).split())
    if ASKS_TIME.search(plain):
        return _NOTES["clock_time"].format(time=_clock(dt))
    if ASKS_DATE.search(plain):
        return _NOTES["clock_date"].format(day=DAYS[dt.weekday()], month=MONTHS[dt.month - 1], date=dt.day)
    if ASKS_DAY.search(plain):
        return _NOTES["clock_day"].format(day=DAYS[dt.weekday()])
    return ""


# Two bodies in one room hear one sentence: the first to submit it is answered. The other is refused when its
# spoken line comes within SAME_S of the first's and reads the same (two recognisers spell one sentence two ways).
# ponytail: a character ratio over the whole line; token or phonetic matching if real pairs of transcripts miss.
SAME_S, SAME_RATIO = 5.0, 0.8


def submit(state: Companion, source: str, turn_id: str, text: str, timing: dict, seen: bool, input: dict | None = None,
           when: str = "", addressed: bool = False, speaker: str = "unknown", now: float | None = None):
    """`addressed` and `speaker` are the body's marks on the line (PROTOCOL.md §3): a line said to Sage opens
    or continues the conversation, and only such a line, not from a guest, is ever written to memory.
    With `now`, a spoken line another body submitted first is refused (same utterance)."""
    state = focus(state, source)
    if seen:
        return state, ()  # a retry after a lost response never starts a second turn
    if state.turn.status == "active":
        raise Refused("busy", "Another turn of this device is running. Retry the same turn_id shortly.")
    if state.turn.status == "unknown":
        raise Refused("unknown_pending", "A reply was interrupted by a restart. The device that started it "
                                         "must send acknowledged with its turn_id.")
    said = _normal(text) if now is not None and (input or {}).get("medium") == "speech" else ""
    if said and any(t.said and now - t.said_at <= SAME_S and SequenceMatcher(None, said, t.said).ratio() >= SAME_RATIO
                    for t in state.lanes):
        raise Refused("duplicate", "Another body heard this line first and answers it. Drop this turn; do not retry.")
    # `when` rides in the turn's input, so the exchange keeps it and the line is rebuilt byte for byte (cache).
    addressed = addressed or (input or {}).get("medium") == "text"  # typed to it: no TV types
    speaker = speaker if speaker in SPEAKERS else "unknown"
    before, reply = (state.exchanges[-1].user, state.exchanges[-1].reply) if state.exchanges else ("", "")
    told = {_told_name(text, before, reply, False, False), *_names(text, capitals=bool(_told(text)))}
    state = replace(state, hushed=tuple(dict.fromkeys(
        (*state.hushed, *filter(None, (_bare(w) for name in told for w in name.split()))))))
    closing = ()
    if addressed:
        if state.said >= SESSION_TURNS:  # a long conversation is remembered in pieces, and goes on
            state, closing = _close(state, "cap")
        state = replace(state, spoke_at=now or 0.0, said=state.said + 1)
    turn = Turn(turn_id, source, "active", text, dict(timing), {**(input or {}), **({"when": when} if when else {})},
                addressed, speaker, said, now if said else 0.0)
    kept = _unheard(input)
    marks = {**({"addressed": True} if addressed else {}), **({"speaker": speaker} if speaker != "unknown" else {})}
    return replace(state, turn=turn), closing + (
        Row("submitted", source, turn_id, {"text": text, "timing": timing, **({"input": kept} if kept else {}), **marks}),)


def _close(state: Companion, reason: str):
    """The conversation ends: memory is owed its lines, and the window is emptied (at the cap, cut to KEPT).
    At the cap the talk goes on and memory waits for a quiet, so the lines out of the window stay in reach.
    After a quiet its notes go too: a card outlived restarts and a day (2026-12-24)."""
    kept = state.exchanges[-KEPT:] if reason == "cap" else ()
    if reason != "cap":
        state = replace(state, topic="", notes=(), notes_idle=0)
    return (replace(state, exchanges=kept, spoke_at=None, said=0, due=state.due + 1,
                    earlier=_aside(state.earlier, _gone(state.exchanges, kept)) if reason == "cap" else ()),
            (Row("session", "kernel", None, {"turns": state.said, "reason": reason}),))


def rest(state: Companion, now: float, idle_s: float = SESSION_IDLE_S):
    """Close the conversation once nothing was said to Sage for `idle_s`: the next one starts from memory, not
    from the last one's lines."""
    if state.spoke_at is None or now - state.spoke_at <= idle_s or any(t.status == "active" for t in turns(state)):
        return state, ()
    return _close(state, "idle")


def _cut(exchange: Exchange) -> list[dict]:
    """A barge-in, noted after the model's own words and never inside them: a note inside the answer
    was copied aloud as "(interrupted)" (live)."""
    if not exchange.interrupted:
        return []
    played = f'after: "{exchange.reply}"' if exchange.reply else "before you said anything"
    return [{"role": "tool", "content": f"(the person interrupted you {played})"}]


PROACTIVE = _PROMPT["proactive"]  # the note that starts a turn of the kernel's own, by its reason
TEXT_NOTES = {PROACTIVE[reason]: note for reason, note in _PROMPT["text_proactive"].items() if reason in PROACTIVE}


def _fitted(example: str, tools) -> str:
    """One of the character's examples with only the tool calls this body can perform: the character names
    feelings ("calming") that one body lists and another does not, and a small model copies what it is shown."""
    line, _, shown = example.partition(" -> ")
    answer = {name: value for name, value in json.loads(shown).items()
              if name == "reply" or not manifest.authorize(name, value, tools)}
    return f"{line} -> {json.dumps(answer, ensure_ascii=False)}"


def _examples(tools) -> str:
    # Positive examples only: small models echo what they see, including a list of phrases not to say.
    return "\n".join((_PROMPT["examples_head"], *(_fitted(example, tools) for example in _PROMPT["examples"])))


EXAMPLES = _examples(())  # for a body with no tools; read here so a character file with a broken example stops the start


def medium(declared: dict) -> tuple[str, str, dict | None]:
    """The wording for how the body puts out a reply (manifest output): persona, examples, and for a text body
    how kernel notes read instead (with no lines ever misheard); None for speech, whose notes read as they are.
    A speaking body is a companion whatever it can do with itself: taught "mostly a move", it answered 53% of
    its turns with no words (journal 11-20)."""
    if declared.get("output", {}).get("medium") == "text":
        return TEXT_PERSONA, TEXT_EXAMPLES, TEXT_NOTES
    return PERSONA, _examples(declared["tools"]), None


def start_proactive(state: Companion, device: str, turn_id: str, reason: str, when: str = ""):
    """A turn the kernel starts for `device` (docs/PROTOCOL.md §9): a note to the model, never the person's words."""
    state = focus(state, device)
    if state.turn.status in ("active", "unknown"):
        raise Refused("busy", "A turn is running; a proactive turn waits for it.")
    text = PROACTIVE[reason]
    return replace(state, turn=Turn(turn_id, device, "active", text, input={"when": when} if when else {})), (
        Row("proactive", "kernel", turn_id, {"reason": reason, "device": device, "text": text}),)


def _failures(exchange: Exchange) -> list[dict]:
    """What the body could not do, then what it reported done, as the body's own reports: tool messages,
    never the person's words. A done result without text is not reported."""
    failed = [f"could not do {call.name}: {call.outcome}" for call in exchange.calls if call.outcome]
    body = f"your {exchange.device} body" if exchange.device else "your body"  # older checkpoints name no device
    done = [f"{call.name} done: {call.done}" for call in exchange.calls if call.done]
    return ([{"role": "tool", "content": f"({body} " + "; ".join(failed) + ")"}] if failed else []) + (
        [{"role": "tool", "content": f"({body}: " + "; ".join(done) + ")"}] if done else [])


COMMON = set(_WORDS["common"])


def sure(input: dict | None) -> bool:
    """Whether a line was typed or heard with confidence SURE or more. The voice sends no confidence: never sure."""
    return (input or {}).get("medium") == "text" or (input or {}).get("confidence", 0) >= SURE


def misheard(line: str, input: dict | None = None) -> bool:
    """Whether a line was only partly heard. Never when typed, a note of the kernel's own, or heard with
    confidence SURE or more. Otherwise: unsure (confidence below SURE), unfinished (no end mark), or repeating
    itself as song lyrics do. Who a line was said to is the body's to judge, before it sends one."""
    input = input or {}
    if line.startswith("[") or sure(input):
        return False
    said, end = re.findall(r"[\w']+", line.lower()), line.rstrip()[-1:]
    if not said or " ".join(said) in COMMON:
        return False
    repeating = any(w[i:i + n] == w[i + n:i + 2 * n] for w in (re.findall(r"[\w']+", part)
                                                            for part in re.split(r"[.!?]", line.lower()))
                    for n in (1, 2, 3) for i in range(len(w) - 2 * n + 1))  # within a sentence
    return end not in ".!?" or "confidence" in input or repeating


BACKCHANNEL = set(_WORDS["backchannel"])


def clips(tools) -> tuple[str, ...]:
    """The emote names a body declared; () when it declared none or left them open."""
    return tuple(next((t.get("inputSchema", {}).get("properties", {}).get("name", {}).get("enum", ())
                       for t in tools if t["name"] == "emote"), ()))


def unclear_streak(state: Companion, device: str) -> int:
    """How many lines in a row were unclear, the newest included, over the turns Sage spoke in."""
    turn = lane(state, device)
    lines = [(turn.text, turn.input), *((x.user, x.input) for x in reversed(state.exchanges)
                                        if x.device in (device, "") and x.reply.strip())]
    return next((n for n, (line, input) in enumerate(lines) if not misheard(line, input)), len(lines))


def repairs(state: Companion, device: str) -> tuple[str, ...]:
    """What the answer to `device`'s newest line must not do again, as names in REPAIRS: ask them to say it
    again (a second unclear line running), say it does not know (it just did), end on a question (it just did).
    Counted from what was said, so nothing is kept for it; none for a note of the kernel's own."""
    if lane(state, device).text.startswith("["):
        return ()
    last = _plain((last_replies(state, device) or ("",))[-1])
    return tuple(name for name, on in (("unclear_again", unclear_streak(state, device) >= 2),
                                       ("unknown_again", bool(ADMITS.search(last))),
                                       ("asked_last", last.rstrip().endswith("?"))) if on)


def moved_on(text: str, again, closed: bool = True) -> str:
    """`text` without the sentences that go round a loop again, whatever the note said: a second "I don't know"
    running, a second "say that again". While streaming (`closed` false) the sentence being written is held:
    it could still become one. Only a sentence that says nothing else is dropped: "I don't know much about cars,
    but the Civic is solid." is an answer, so every clause of it must go round the loop, filler aside.
    ponytail: patterns (the character's) over clauses cut at commas and "but"; a miss is one more "I don't know",
    never a lost answer. evals/companion.py on a journal counts both."""
    dropped = [loop for name, loop in (("unclear_again", ASKS_AGAIN), ("unknown_again", ADMITS)) if name in again]
    if not dropped:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    def loops(sentence: str) -> bool:
        plain = _plain(sentence).strip()
        clauses = [clause.strip() for clause in CLAUSE.split(plain) if clause.strip(" .!?") not in FILLER]
        return any(loop.search(plain) for loop in dropped) and all(
            any(loop.search(clause) for loop in dropped) for clause in clauses)
    return " ".join(sentence for sentence in (sentences if closed else sentences[:-1]) if not loops(sentence))


def move_only(state: Companion, device: str, tools) -> str:
    """The kernel's own answer to `device`'s newest heard line, as model output: a move and no words; "" to
    ask the model. A bare "yeah"/"okay" when Sage did not just ask, or one more unclear line after MAX_UNCLEAR - 1
    running: by then it has asked and guessed, and waits for a clear line. Never to distress.
    ponytail: a list of backchannels; the body's gate decides who a line was for before it is sent."""
    turn = lane(state, device)
    if turn.text.startswith("[") or turn.input.get("medium") != "speech" or DISTRESS.search(_plain(turn.text)):
        return ""
    words = set(_normal(turn.text).split())
    asked = (last_replies(state, device) or ("",))[-1].rstrip().endswith("?")  # "Yeah." to its question is an answer
    if not (words and words <= BACKCHANNEL and not asked or unclear_streak(state, device) >= MAX_UNCLEAR):
        return ""
    names, listed = [tool["name"] for tool in tools], clips(tools)
    feeling = LISTENING if not listed or LISTENING in listed else listed[0]
    return json.dumps({"reply": "", **({"emote": {"name": feeling}} if "emote" in names else {})})


def last_replies(state: Companion, device: str) -> tuple[str, ...]:
    """The replies heard on `device`, as said."""
    return tuple(x.reply for x in state.exchanges if x.device in (device, "") and x.reply.strip())[-RECENT:]


def crisis_answer(line: str, input: dict | None = None) -> str:
    """The kernel's own answer to a person who may hurt themselves, however unclearly heard; "" otherwise."""
    plain = _plain(line).strip()
    if (input or {}).get("media", {}).get("moment") or plain.startswith("["):  # the TV's line, or a kernel note
        return ""
    return CRISIS_LINE if CRISIS.search(plain) else ""


def needs_words(line: str, input: dict | None = None) -> str:
    """What to say if the model stays silent on `line`: a direct question or distress always gets words. "" when
    silence is fine. ponytail: a naive reading of questions ("How nice." counts); a false hit costs a few words."""
    if (input or {}).get("media", {}).get("moment"):
        return ""  # the TV's line, not the person's: a move is answer enough
    plain = _plain(line).strip()
    if plain.startswith("["):  # a kernel note
        return ""
    if crisis := crisis_answer(line, input):
        return crisis
    if DISTRESS.search(plain):
        return DISTRESS_LINE
    if (input or {}).get("medium") == "speech" and misheard(line, input):  # "How do you": cut off, not asked;
        return ""  # a garbled question is the model's to ask about, never the last resort's to wave away
    asked = "?" in plain or any(QUESTION.match(sentence.strip()) for sentence in re.split(r"[.!]", plain))
    return (WATCHING_LINE if (input or {}).get("media") else QUESTION_LINE) if asked else ""


# What a 4B model cannot know: what is fresh, what is out in the world, or a plain "look it up". A rule, not a
# second model call (~1 s each); ponytail: patterns, a classifier on labelled turns (Adaptive-RAG,
# arXiv 2403.14403) when the replay shows misses.
FRESH = re.compile(_RULES["fresh"], re.IGNORECASE)
# A request opens its sentence ("Can you look it up?"); "Google" inside a heard song line is none.
LOOK_UP = re.compile(_RULES["look_up"], re.IGNORECASE)
WHO_IS = re.compile(_RULES["who_is"])  # a name: "Who is Taylor Swift?"
# About Sage's own words or thoughts ("what were you talking about when you said..."): its history answers.
ABOUT_SAGE = re.compile(_RULES["about_self"], re.IGNORECASE)


def _bare(word: str) -> str:
    return re.sub(r"(['\u2019]s|[^\w-])+$", "", word).lower()


def _names(fact: str, capitals: bool = True) -> set[str]:
    """The names in a record, lower case: every word with a capital inside a sentence (if `capitals`), and up to three words after
    what tells a name (NAMES, MY_NAME), in any case: a line typed or heard may have no capital. They end with the sentence
    or at a stopword, but the first is taken whatever it is ("my name is Will").
    ponytail: "my name is abhay show me ..." gives up "show" too: a search may lose a word, never gain a name.
    Missed, in lower case: "i'm abhay", "abhay is my name"."""
    found = set(re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][\w-]+", fact)) if capitals else set()
    for told in (*NAMES.finditer(fact), *MY_NAME.finditer(fact)):
        first, *rest = re.split(r"[.!?]", fact[told.end():])[0].split()[:3] or [""]
        found |= {first, *takewhile(lambda word: _bare(word) not in STOPWORDS, rest)}
    return {_bare(word) for word in found} - {""}


def needs_search(line: str, input: dict | None, facts: tuple[str, ...], told: frozenset[str] = frozenset()) -> str:
    """The query to ask the web for `line`, or "" when its answer needs no web. Never for a line that may be
    misheard: noise does not leave the Mac. Never for one about hurting oneself, nor held to be offered (`asked_web`).
    Names are dropped: those in the records' texts `facts`
    (`_names`), and every word `told` as one (`Companion.hushed`): the line alone leaves, never memory or history."""
    if line.startswith("[") or misheard(line, input) or crisis_answer(line, input) or not (needs_words(line, input) or LOOK_UP.search(line)):
        return ""
    if ABOUT_SAGE.search(line) and not LOOK_UP.search(line):
        return ""
    about = ((input or {}).get("media") or {}).get("about", "")
    if not (FRESH.search(line) or LOOK_UP.search(line) or WHO_IS.search(line) or about):
        return ""
    names = {name for fact in facts for name in _names(fact)} | told
    words = [w for w in line.split() if _bare(w) not in names]
    query = " ".join(words) + (f" {about}" if about else "")  # "Who's leading?" while a race is on
    return query if _terms(re.sub(_RULES["search_drop"], "", query, flags=re.IGNORECASE)) else ""


OFFER_SEARCH, AGREES = _PROMPT["offer_search"], set(_WORDS["agrees"])
AGREE_PHRASES = re.compile(r"\b(?:" + "|".join(a for a in AGREES if " " in a) + r")\b")  # "why not": yes, "not": no


def asked_web(turn: Turn, query: str, held: str = "") -> tuple[str, str]:
    """(the query to search now, the query to hold and offer) for the newest line `turn`, whose own query is `query`
    (`needs_search`); `held`: offered on this body's line before. A search runs only when Sage is sure it was asked:
    the line was said to Sage, in the owner's voice or typed. Heard clearly is not said by the owner: a 0.99 line from
    a TV or a guest is offered (§38). A yes to the offer, said to Sage, runs the held query. Otherwise nothing leaves: an overheard line (a TV's, 2026-12-24) once sent the person's words to the web.
    ponytail: anything but a yes drops the held query, an overheard line between offer and yes too."""
    said = _normal(turn.text)
    asks_back = turn.text.rstrip().endswith("?") and not said.endswith("why not")  # "okay?" asks, "why not?" agrees (§40)
    if held and turn.addressed and said and not asks_back and set(AGREE_PHRASES.sub("yes", said).split()) <= AGREES:
        return held, ""
    if not query or turn.addressed and (turn.speaker == "owner" or (turn.input or {}).get("medium") == "text"):
        return query, ""
    return "", query


def offering(prompt: CompiledPrompt) -> CompiledPrompt:
    """`prompt` with its newest line telling the model to offer the search it did not run (`asked_web`), and not
    to end on no question: the offer is one, even after the last reply asked (an offer too, as often as not)."""
    *before, newest = prompt.context
    content = newest["content"].replace("\n\n" + REPAIRS["asked_last"], "") + "\n\n" + OFFER_SEARCH
    return replace(prompt, context=(*before, {**newest, "content": content}))


def _heard(line: str, input: dict | None = None) -> str:
    """The newest line as the model sees it: information, framed with what else it may have been when it
    was only partly heard. Only the newest: a history of "(unclear)" lines taught the model that all are."""
    if not misheard(line, input):
        return line
    others = ", ".join(f'"{other}"' for other in (input or {}).get("alternatives", ()))
    return f'heard (unclear): "{line}"' + (f" (or {others})" if others else "")


SAW = "(your {} body's camera saw: "  # how a sight opens, and no other act


def act(state: Companion, source: str, data: dict):
    """A body's own act or aside (acted, v1.1): journaled, never a model call, and told to the model just
    before the next line, inside that line's exchange, so it takes no place in the window of its own."""
    known = state.acts + tuple(a for exchange in state.exchanges for a in exchange.acts)
    if any(a.device == source and a.act_id == data["act_id"] for a in known):
        return state, ()  # a retry after a lost response. ponytail: only acts still in memory are known

    def cut(value) -> str:
        return " ".join(str(value).split())[:DONE_TEXT]
    what = data["what"] + (" " + cut(json.dumps(data["input"], ensure_ascii=False)) if "input" in data else "")
    outcome = data["status"] + (f" ({cut(data['reason'])})" if data.get("reason") else "")
    said = f'; you said "{spoken}"' if (spoken := cut(data.get("said", ""))) else ""
    told = Act(source, data["act_id"], f"{SAW.format(source)}{cut(data['input'])})" if data["what"] == "saw"
               else f"(your {source} body, on its own ({cut(data['origin'])}): {what}: {outcome}{said})")
    mine, rest = _own(state.acts, source)
    return (replace(state, acts=rest + (mine + (told,))[-MAX_ACTS:]),
            (Row("acted", source, None, {k: v for k, v in data.items() if k != "kind"}),))


def _own(acts, device: str) -> tuple[tuple[Act, ...], tuple[Act, ...]]:
    """`device`'s acts, then every other body's: each body's are kept and cleared on their own."""
    return tuple(a for a in acts if a.device == device), tuple(a for a in acts if a.device != device)


def _acts(acts, device: str, mine: bool = True) -> list[dict]:
    """The acts of `device`'s own body: another body's are its own business, plan JSON and all. On a guest's turn
    (not `mine`) only what it saw: an aside names the song the owner asked about, or calls the owner by name."""
    return [{"role": "tool", "content": a.text} for a in acts
            if a.device == device and (mine or a.text.startswith(SAW.format(device)))]


def _narrated(exchange: Exchange, aside: bool = False) -> dict:
    """An exchange on another body, told in one line: its answer JSON, tools and reports would be echoed as
    this body's own (design §10 row 5). A guest's exchange likewise, on a turn that is not a guest's: in full it
would read as the person's own line; and one not said to Sage (`aside`), on a turn that is. ponytail: each side cut to DONE_TEXT; a summary if that loses too much."""
    def cut(text) -> str:
        return " ".join(text.split())[:DONE_TEXT]
    they = "" if exchange.user.startswith("[") else f'{"someone" if aside else "they"} said "{cut(exchange.user)}"; '  # [a kernel note]
    said = f'you said "{cut(exchange.reply)}"' if exchange.reply else "you said nothing"
    where = "a guest" if exchange.guest else "overheard, not said to you" if aside else f"on {exchange.device}"
    return {"role": "tool", "content": f"({where}) {they}{said}"}


def take_notes(state: Companion, source: str, topic: str, passages, guest: bool = False):
    """Notes replace the last ones; an empty topic with no passages clears them. `guest`: looked up for a guest's
    line. ponytail: a body's own notes (a song) do not say who asked, so no guest is shown them; let the body
    mark them with Sage-Speaker if guests miss it."""
    passages = tuple(passages)
    return (replace(state, topic=topic if passages else "", notes=passages, notes_idle=0, notes_guest=guest),
            (Row("notes", source, None, {"topic": topic, "passages": list(passages)}),))


STOPWORDS = frozenset(_WORDS["stopwords"])


@lru_cache(maxsize=2 * MAX_RECORDS)  # a search reads every line ever kept, and nearly all are as they were
def _terms(text: str) -> tuple[str, ...]:
    """Words for matching. ponytail: a crude suffix strip (produced ~ producer); a real stemmer if it misses."""
    return tuple(re.sub(_RULES["suffix"], "", w) if len(w) > 4 else w
                 for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS)


def relevant(passages: tuple[str, ...], query: str, k: int = NOTES_SHOWN) -> list[str]:
    """Up to `k` passages that match `query`, best by BM25, in their own order; none if nothing matches."""
    docs = [_terms(p) for p in passages]
    if not docs:
        return []
    n, average = len(docs), sum(map(len, docs)) / len(docs) or 1
    held = {term: sum(term in doc for doc in docs) for term in set(_terms(query))}  # how many passages hold each word

    def score(doc):
        total = 0.0
        for term in held.keys() & set(doc):
            df, f = held[term], doc.count(term)
            total += math.log(1 + (n - df + 0.5) / (df + 0.5)) * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(doc) / average))
        return total
    scores = [score(doc) for doc in docs]
    ranked = sorted(range(n), key=lambda i: -scores[i])[:k]  # stable: ties keep the most useful first
    return [passages[i] for i in sorted(i for i in ranked if scores[i] > 0)]  # never pad with what matched nothing


LINK = re.compile(r"\S+://\S+|\b(?:[\w-]+\.)+[a-z]{2,}\b\S*", re.IGNORECASE)  # a URL or bare domain, no words


def _notes_match(state: Companion) -> tuple[list[str], bool]:
    """The passages after the card that match the newest line, and whether the line is about them: it names
    the topic, or the matched passages hold at least half its words. Live (2026-12-24): one shared word ("want",
    or "coming" ~ the "com" of a link) matched, so the card never stopped lingering after a web search; and the
    topic is named only when the line holds half its words (a whole search line as topic shared "yeah" with
    "Yeah, why not?")."""
    query = state.turn.text  # a line with no words of its own, "Where?", is read with the one before it
    if not _terms(query):
        query = state.exchanges[-1].user if state.exchanges else ""
    passages = state.notes[1:]
    plain = tuple(LINK.sub(" ", p) for p in passages)
    found = relevant(plain, query)
    matched = [passages[plain.index(p)] for p in found]
    words, held, topic = set(_terms(query)), {t for p in found for t in _terms(p)}, set(_terms(state.topic))
    return matched, 2 * len(words & held) >= len(words) > 0 or 2 * len(words & topic) >= len(topic) > 0


def _notes(state: Companion) -> str:
    """Notes only on a line they match or that names their topic (owner, 2026-10-22): shown on every line,
    they were answered from when the person talked of something else. For NOTES_LINGER turns after they
    arrive or last match, the card alone stays on, so "When did it come out?" still has the date."""
    if not state.topic:
        return ""
    matched, about = _notes_match(state)
    if about:
        shown = state.notes[:1] + tuple(matched or state.notes[1:1 + NOTES_SHOWN])
    elif state.notes_idle < NOTES_LINGER:
        shown = state.notes[:1]
    else:
        return ""
    return "\n\n" + NOTES.format(topic=state.topic) + "".join(f"\n- {p}" for p in shown)


def _watching(input: dict | None) -> str:
    """What is on nearby, on the newest line only (like notes): every line would carry the commentary."""
    media = (input or {}).get("media")
    if not media:
        return ""
    heard = "".join(f"\n- {line}" for line in media.get("heard", ()))
    return "\n\n" + WATCHING.format(about=media.get("about") or _PROMPT["on_screen"]) + heard


def _unheard(input: dict | None) -> dict | None:
    """`input` without what the body heard on the TV: this turn's context only, never kept (§11)."""
    if not input or "media" not in input:
        return input
    return {**input, "media": {k: v for k, v in input["media"].items() if k != "heard"}}


def told(exchange: Exchange) -> bool:
    """Whether the model is shown `exchange`: Sage spoke in it, or a tool of it failed, was refused or reported
    something. A turn it answered with no words is not conversation: 53% of its own past turns in the prompt
    were empty replies it then copied (journal 11-20). ponytail: a wordless turn's tool is not shown while it
    still runs ("What are you doing?" mid-song has no trace); show open calls if that is missed."""
    return bool(exchange.reply.strip()) or any(call.outcome or call.done for call in exchange.calls)


def _worth(exchanges, open) -> tuple[Exchange, ...]:
    """`exchanges` without those that tell nothing and never will: no words, and no tool still to report."""
    running = {effect.sequence for effect in open}
    return tuple(x for x in exchanges if told(x) or any(call.sequence in running for call in x.calls))


def windowed(exchanges: tuple[Exchange, ...], exchange: Exchange) -> tuple[Exchange, ...]:
    """`exchanges` with one more, if Sage spoke in it or chose a tool: the tool's result needs its exchange to
    settle on, and `_settle` lets the exchange go if that result tells nothing (`told`)."""
    if not (exchange.reply.strip() or exchange.calls):
        return exchanges
    exchanges += (exchange,)
    return exchanges if len(exchanges) <= WINDOW else exchanges[-KEPT:]


def _gone(before, after) -> tuple[Exchange, ...]:
    """The exchanges of `before` that are not in the window `after`, a turn Sage had no words for among them."""
    return tuple(x for x in before if all(x is not kept for kept in after))


def _aside(earlier: tuple[str, ...], gone) -> tuple[str, ...]:
    """`earlier` with the lines of the exchanges `gone` from the window, each only if it may be remembered
    (`who`: said to Sage, clearly heard, not by a guest), whole up to RECALL_CHARS; the newest SESSION_TURNS."""
    return (earlier + tuple(x.user[:RECALL_CHARS] for x in gone if x.who))[-SESSION_TURNS:]


def _earlier(state: Companion) -> str:
    """Up to EARLIER_SHOWN lines said earlier in this conversation and out of the window that match the newest
    line, on that line only (like notes), in the person's own words."""
    if state.turn.text.startswith("["):
        return ""
    found = relevant(state.earlier, state.turn.text, EARLIER_SHOWN)
    return "\n\n" + EARLIER + "".join(f'\n- "{line}"' for line in found) if found else ""


def compile_prompt(state: Companion, device: str, declared: dict, today=None, embed=None) -> CompiledPrompt:
    """The prompt for the current turn of `device`, whose manifest is `declared`. With the time `today`, in the
    person's zone, each record says how long ago it was said (`ago`), and what is older than FRONT_DAYS shows only
    when the newest line asks for it. With `embed`, owner lines near the newest line by meaning ride on it too.

    The body's senses and tools follow the persona, the same on every turn of that device. Another
    body's exchanges are one narrated line each. This body's past answers appear as the JSON the model gave, cut to what was heard, each followed by what its
    body could not do, if anything. Every message is rebuilt byte for byte as it was sent, reminder and
    the model's own answer included, so the model server's prompt cache holds (bench/LEDGER.md "kernel").
    What is said of the newest line alone is not kept, so the turn after re-reads from that line: its notes,
    its "(unclear)" mark and what its answer must not do again (`repairs`). An exchange the kernel's last
    resort answered is left out: those are not the model's words, and it would say them again as its own.
    """
    persona, examples, typed = medium(declared)
    # Memory is the owner's: a turn the body says a guest spoke is compiled with none of it, block or ride-along,
    # so no phrasing can read it back. A body that sends no mark cannot tell voices apart (no voiceprint
    # enrolled): every voice is its person's there, as it was before voiceprints, or the owner would lose
    # their own memory. ponytail: the model server re-reads the prompt after a guest's turn (the system text changed).
    # The same line runs through the conversation's earlier exchanges. A guest's turn holds only those a guest
    # spoke: every other was answered with memory in the prompt, so its reply may say what is remembered (a
    # read-back, an answer that used a record), and a guest's were themselves compiled from guests' alone.
    # A turn that is not a guest's holds a guest's exchange as one narrated line, never as its person's own.
    # ponytail: the owner's own line scored as a guest's is answered without the conversation so far; a body
    # unsure of the voice should send no mark rather than `guest` if that is heard too often.
    mine = state.turn.speaker != "guest"
    # What the person said earlier in the conversation is theirs like the records are: a guest's turn holds none.
    # Nor the notes, unless a guest's line looked them up: withheld here, still held for the person's next turn.
    state = replace(state, facts=state.facts if mine else (), earlier=state.earlier if mine else (),
                    topic=state.topic if mine or state.notes_guest else "")

    def framed(line: str, input: dict | None = None, newest: bool = False) -> str:
        when = f"[{input['when']}]\n" if input and input.get("when") else ""
        if (input or {}).get("media", {}).get("moment"):
            return when + MOMENT.format(line=line)
        return when + ((_heard(line, input) if newest else line) if typed is None else typed.get(line, line))
    context = []
    for exchange in state.exchanges:
        if exchange.reply in RESORTS or not told(exchange) or (not mine and not exchange.guest):
            continue
        # older checkpoints name no device: one body's, in full
        # A body that marks this line as said to Sage did not mark that one: told as overheard, as no line of theirs.
        aside = exchange.overheard and state.turn.addressed and not (exchange.user.startswith("[") or exchange.input.get("media"))
        if exchange.device not in (device, "") or (mine and exchange.guest) or aside:
            context += [*_acts(exchange.acts, device, mine), _narrated(exchange, aside)]
            continue
        context += [*_acts(exchange.acts, device, mine),
                    {"role": "user", "content": framed(exchange.user, exchange.input) + reminder(declared)},
                    {"role": "assistant", "content": _answer(exchange)}, *_cut(exchange), *_failures(exchange)]
    context += _acts(state.acts, device, mine)
    context.append({"role": "user", "content": framed(state.turn.text, state.turn.input, True) + _watching(state.turn.input)
                    + _notes(state) + _recalled(state, today, embed) + _earlier(state)
                    + reminder(declared) + "".join("\n\n" + REPAIRS[name] for name in repairs(state, device))})
    # Memory last: it changes only between conversations, and then the rest of the prefix stays cached.
    # ponytail: and at midnight, when every "today" becomes "yesterday": one re-read of the history a day.
    system = persona + "\n\n" + examples + "\n\n" + manifest.describe(device, declared) + "\n\n" + (
        recall(state.facts, today, bool(_name_of(state, state.turn.speaker))) if mine else WITHHELD)
    return CompiledPrompt(system, tuple(context), manifest.format_schema(declared["tools"], manifest.max_chars(declared)))


def _answer(exchange: Exchange) -> str:
    """The model's answer as it streamed when it says what was kept; re-serialized when cut or fixed."""
    answer = {"reply": exchange.reply, **{call.name: call.input for call in exchange.calls}}
    try:
        if json.loads(exchange.output) == answer:
            return exchange.output
    except ValueError:
        pass
    return json.dumps(answer)


def reminder(declared: dict) -> str:
    """A one-line reminder of the device's tools for the newest message (bench/LEDGER.md "kernel":
    without it, qwen3:1.7b at temperature 0.4 chose no emote in 12 turns; with one, 12 of 12)."""
    names = [tool["name"] for tool in declared["tools"]]
    # About the JSON, not about speech: "(You may add emote.)" was copied aloud as "(emote: )" and
    # "You may also use your emote tool." was said as the whole reply (live run 3; bench/LEDGER.md).
    stay = TEXT_STAY if declared.get("output", {}).get("medium") == "text" else STAY
    return "\n\n" + stay + ("\n" + _NOTES["fields"].format(names=", ".join(names)) if names else "")


# Repeats -----------------------------------------------------------------------------------

def _normal(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def recent_replies(state: Companion, device: str) -> tuple[str, ...]:
    """The last RECENT replies heard on `device`, normalised."""
    heard = [_normal(x.reply) for x in state.exchanges if x.device in (device, "") and x.reply.strip()]
    return tuple(heard[-RECENT:])


ASKS_TO_REPEAT = re.compile(_RULES["asks_to_repeat"])


def asks_to_repeat(line: str) -> bool:
    """Whether the person asks to hear the last reply again: then repeating it is the honest answer."""
    return bool(ASKS_TO_REPEAT.search(_plain(line).strip()))


def repeats(recent, text: str) -> bool:
    """Whether `text` says one of `recent` again, word for word."""
    return bool(said := _normal(text)) and said in recent


def may_repeat(recent, text: str) -> bool:
    """Whether a reply still streaming could turn out to repeat one of `recent` (so it is held back)."""
    said = _normal(text)
    return bool(said) and any(reply.startswith(said) for reply in recent)


def wordless(output: str) -> str:
    """The model's answer with its moves and no words, as model output: what a repeat becomes on a line
    that needs no words, instead of a second call that paraphrased the first."""
    return json.dumps({"reply": "", **dict(speech.parse_output(output)[1])})


def retry_prompt(prompt: CompiledPrompt, note: str) -> CompiledPrompt:
    """The same prompt, with a note on the newest message."""
    *rest, newest = prompt.context
    return replace(prompt, context=(*rest, {**newest, "content": newest["content"] + "\n\n" + note}))


# Senses ------------------------------------------------------------------------------------

# Narrow, first-person claims of each sense; idioms such as "I see what you mean" and "Let me see" pass.
CLAIMS = {sense: re.compile(claim) for sense, claim in _RULES["claims"].items()}
CAN = {"speech": "hear you", "vision": "see you", "touch": "feel touch"}


def _plain(text: str) -> str:
    return text.lower().replace("\u2019", "'")


def false_senses(text: str, senses) -> list[str]:
    """The senses the body did not declare that `text` claims, in a fixed order."""
    return [sense for sense, claim in CLAIMS.items() if sense not in senses and claim.search(_plain(text))]


def sense_note(claimed) -> str:
    verbs = " or ".join(manifest.SENSES[sense] for sense in claimed)
    return f"[This body cannot {verbs}. Do not say you can; say you cannot.]"


# Sage never claims to be sentient (owner rule): narrow, first-person claims of life, consciousness or feelings.
# "I'm not alive" and "I feel like a nap" pass. ponytail: patterns, and "I don't think I'm alive" is a
# false hit, put right by the same line; a classifier only if a replay shows misses.
ALIVE = re.compile(_RULES["alive"])
FORMING = re.compile(_RULES["forming"])  # could still become one
ALIVE_LINE = _LINES["alive"]
ALIVE_NOTE = _PROMPT["alive_note"]


def claims_life(text: str) -> bool:
    """Whether `text` says, in the first person, that Sage is alive, conscious or has feelings."""
    return bool(ALIVE.search(_plain(text)))


def honest(text: str, senses) -> str:
    """`text` with each sentence claiming a missing sense replaced, once, by what the body can do, and each
    claiming to be alive or to have feelings, once, by ALIVE_LINE."""
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        line = ""
        if claimed := false_senses(sentence, senses):
            can = [CAN[sense] for sense in CAN if sense in senses]
            line = (f"I can't {' or '.join(manifest.SENSES[s] for s in claimed)} yet"
                    + (f"; I can only {' and '.join(can)}." if can else "."))
        elif claims_life(sentence):
            line = ALIVE_LINE
        if line:
            sentence = "" if line in out else line
        out.append(sentence)
    return " ".join(filter(None, out))


# Parts -------------------------------------------------------------------------------------

# A body lists its parts, each with one true sentence (manifest `parts`). The model once told a person beside
# Reachy's camera "Cameras? I don't have any to turn off." (journal 2026-12-26, preregistered §41).
FORMING_DENIAL = re.compile(_RULES["forming_denial"])
OPENER = re.compile(r"^(?:(?:sage|hey|hi|um|uh|so|okay|ok|well|wait|and|but) )+")


@lru_cache(maxsize=256)
def _of_part(rule: str, words: tuple[str, ...]) -> re.Pattern:
    return re.compile(_RULES[rule].replace("PART", "(?:" + "|".join(sorted(words, key=len, reverse=True)) + ")"))


def part_answer(line: str, parts) -> str:
    """The body's own sentence for a line that asks only whether it has a part, or only tells it to switch one off
    that it cannot (`off`): the model said "Okay, cameras are off", and nothing was. "" otherwise: the model's."""
    plain = OPENER.sub("", " ".join(re.sub(r"[^\w\s'-]", " ", _plain(line)).split()), count=1)
    fixed = [part for part in parts if "off" in part]
    if fixed and _of_part("asks_off", tuple(word for part in fixed for word in part["words"])).fullmatch(plain):
        return " ".join(part["off"] for part in fixed if set(part["words"]) & set(plain.split()))
    return next((part["say"] for part in parts if _of_part("asks_part", tuple(part["words"])).fullmatch(plain)), "")


def _denial(text: str, parts):
    """The first untrue word on a part in `text`: (where, what is true instead). A part it has is denied (`say`), or
    one it cannot switch off is said to be off (`off`). None if there is none."""
    plain = _plain(text)
    found = ((match, part[key]) for part in parts for rule, key in (("denies_part", "say"), ("claims_off", "off")) if key in part
             if (match := _of_part(rule, tuple(part["words"])).search(plain)))
    return min(found, key=lambda hit: hit[0].start(), default=None)


def denied(text: str, parts) -> bool:
    return _denial(text, parts) is not None


def owns_up(text: str, parts) -> str:
    """`text` up to its first untrue word on a listed part (`_denial`), then the body's own sentence. The rest is let
    go, for it was built on that ("Camera's off. No eyes scanning tonight.")."""
    if not (hit := _denial(text, parts)):
        return text
    match, true = hit
    start = match.end("named") if match.groupdict().get("named") else match.start() + len(re.match(r"[^\w]*", match[0])[0])
    return f"{text[:start].rstrip()} {true}".strip()


def may_deny(text: str, parts) -> bool:
    """Whether a reply still streaming holds, or could still open, an untrue word on a listed part (so it is held)."""
    if not parts:
        return False
    fixed = tuple(word for part in parts if "off" in part for word in part["words"])
    return (denied(text, parts) or bool(FORMING_DENIAL.search(_plain(text)))
            or bool(fixed and _of_part("forming_off", fixed).search(_plain(text))))


def may_claim(text: str, senses) -> bool:
    """Whether a reply still streaming opens with what could be a claim of a missing sense, or holds or could
    still become a claim to be alive (so it is held)."""
    if claims_life(text) or FORMING.search(_plain(text).rstrip(" ,")):
        return True
    if not any(sense not in senses for sense in CLAIMS):
        return False
    said = re.findall(r"[a-z']+", _plain(text))
    if not said or said[0] not in _WORDS["claim_openers"]:
        return bool(false_senses(text, senses))
    return len(said) < OPENING_WORDS or bool(false_senses(text, senses))


def rejected(state: Companion, turn_id: str, prompt: CompiledPrompt, output: str, reason: str):
    """The journal row for an answer the kernel refused to deliver, while its turn still runs."""
    if state.turn.turn_id != turn_id or state.turn.status != "active":
        return ()
    return (Row("rejected", "kernel", turn_id, {"prompt": asdict(prompt), "output": output, "reason": reason}),)


def decided(state: Companion, turn_id: str, prompt: CompiledPrompt, output: str, tools, sequence: int, now: float,
            senses=None, streamed: str = "", parts=(), model_timing: dict | None = None):
    """Record what the model answered and, if its turn is still running, deliver what it decided.

    `sequence` is the journal sequence the first row will get. Tool effects are listed just
    before the reply, all in one transaction.
    """
    turn = state.turn
    reply, calls, problem = speech.parse_output(output)
    text = speech.speakable(speech.whole_sentences(reply, prompt.max_reply), manifest.labels(tools), True, tuple(tool["name"] for tool in tools))
    if senses is not None:  # the last resort, after the guard's retry
        text = speech.whole_sentences(honest(text, senses), prompt.max_reply)  # the kernel's line may be the longer
    if parts:
        text = speech.whole_sentences(owns_up(text, parts), prompt.max_reply)
    again = repairs(state, turn.source or "")
    text = moved_on(text, again)
    if not text.startswith(streamed):  # a last-resort fix would unsay what the device already played
        text = streamed  # ponytail: what was heard wins; the guards' streaming holds keep this rare
    record = Row("decided", "kernel", turn_id, {"prompt": asdict(prompt), "output": output, "problem": problem,
                                                **({"model_timing": model_timing} if model_timing else {})})
    if turn.turn_id != turn_id or turn.status != "active":
        return state, (record,)  # stopped or interrupted meanwhile: nothing more is delivered
    if not text:  # the last resort, after `_think`'s retry; itself a "don't know", so right after one it moves on
        resort = needs_words(turn.text, turn.input)
        resort = MOVE_ON_LINE if resort in RESORTS and "unknown_again" in again else resort
        text = speech.whole_sentences(resort, prompt.max_reply)
    rows, opened, recorded = [record], [], []
    for name, value in calls:
        if error := manifest.authorize(name, value, tools):
            recorded.append(Call(name, value, None, error))
            continue
        at = sequence + len(rows)
        rows.append(Row(name, "kernel", turn_id, {"input": value}, target=turn.source))
        max_s = next(tool.get("max_s") for tool in tools if tool["name"] == name)
        opened.append(Open(at, turn.source, turn_id, name, None if max_s is None else now + max_s + GRACE_S))
        recorded.append(Call(name, value, at))
    reply_sequence = None
    if text:
        reply_sequence = sequence + len(rows)
        rows.append(Row("reply", "kernel", turn_id, {"text": text}, target=turn.source))
        opened.append(Open(reply_sequence, turn.source, turn_id, "reply", now + REPLY_TIMEOUT_S))
    rows.append(Row("completed", "kernel", turn_id))
    mine, rest = _own(state.acts, turn.source)
    exchange = Exchange(turn.text, text, reply_sequence, tuple(recorded), turn.source, input=_unheard(turn.input),
                        acts=mine if text else (), output=output, guest=turn.speaker == "guest",  # with no words they wait in `acts`: told once
                        overheard=not turn.addressed, who=_whose(turn))
    exchanges = windowed(state.exchanges, exchange)
    idle = 0 if state.topic and _notes_match(state)[1] else state.notes_idle + 1  # judged before the turn is added
    # What the body did on its own is told with the next line Sage speaks to: an unkept exchange leaves it waiting.
    return replace(state, turn=replace(turn, status="completed", text=""), open=state.open + tuple(opened),
                   acts=rest if text else state.acts, exchanges=exchanges, notes_idle=idle,
                   earlier=_aside(state.earlier, _gone((*state.exchanges, exchange), exchanges))), tuple(rows)


# Memory ------------------------------------------------------------------------------------

def _newest(facts) -> list[dict]:
    """Records, the owner's first, newest first within each: of two that disagree, the later is read first."""
    return sorted(facts, key=lambda r: (r["who"] != "owner", -r["at"], -r["id"]))


def _quoted(record: dict, today) -> str:
    """A line as it was said. A "tomorrow" said on another day is told as the day it meant."""
    when = ""
    if today and record["at"] > 0 and TOMORROW.search(record["text"]):
        days = (today.date() - datetime.fromtimestamp(record["at"], today.tzinfo).date()).days
        when = TOMORROW_IS.replace("{when}", _days_ago(days - 1)) if days > 0 else ""
    if record.get("about") and (word := _pronoun(record["text"])):
        when += ABOUT.replace("{word}", word).replace("{name}", record["about"])
    return f'"{record["text"]}"{when}'


def _unbroken(records) -> list[dict]:
    """`records`, newest first, but a line that stops at a comma before the one that goes on from it. Shown second half
    first, a list said in two breaths came back whole in 5 of 20 replies; in the order said, 20 of 20 (2026-12-21).
    ponytail: only a comma tells; a list cut at a full stop stays newest first, as "No, Saturday." must."""
    runs = []
    for record in records:
        if runs and record["text"].rstrip().endswith(",") and 0 <= runs[-1][0]["at"] - record["at"] <= NEAR_S:
            runs[-1].insert(0, record)
        else:
            runs.append([record])
    return [record for run in runs for record in run]


def _listed(records, today) -> str:
    """Records as the model is shown them, a line for each time of saying: `They said last night: "..." "..."`, so "I"
    is never read as Sage. One that is no quote is in the words of an earlier kernel or of the owner's command:
    "Likes oolong tea. (said 2 days ago)". The phrase dates the saying, not the thing said."""
    out = []
    for (said, when), group in groupby(records, lambda r: (r["kind"] == "said", ago(r["at"], today) if today else "")):
        if said:
            out.append(QUOTED.replace("{when}", when and " " + when).replace("{text}", " ".join(_quoted(r, today) for r in _unbroken(group))))
            continue
        for record in group:
            told = AS_KIND.get(record["kind"], "{text}").replace("{text}", record["text"])
            out.append(SAID.format(text=told, when=when) if when else told)
    return "".join(f"\n- {line}" for line in out)


def _apart(records, today, head: str = "") -> str:
    """`records` under `head`; what a voice it could not place said under its own note: it is used, and nobody is
    greeted by name from it."""
    mine, other = ([r for r in records if (r["who"] == "owner") is own] for own in (True, False))
    return (head + _listed(mine, today) if mine or head == MEMORY else "") + (
        f"\n{UNPLACED}{_listed(other, today)}" if other else "")


def _fitting(records, today, head: str = "", room: int = RECALL_CHARS) -> list[dict]:
    """As many of `records`, in their order, as fit `room` characters as `_apart` shows them. One with no room whole is
    shown cut at MAX_FACT, or passed over: it never takes the place of a shorter one after it."""
    shown = []
    for record in records:
        for way in (record, {**record, "text": _clean(record["text"]) + "\u2026"})[:2 if len(record["text"]) > MAX_FACT else 1]:
            if len(_apart([*shown, way], today, head)) <= room:
                shown.append(way)
                break
    return shown


def _recent(record: dict, today) -> bool:
    return today is None or (today.date() - datetime.fromtimestamp(record["at"], today.tzinfo).date()).days <= FRONT_DAYS


def _lasting(facts) -> list[dict]:
    """Of these older lines, those that stay true, newest first. One that shares a word with a later line is left out:
    that line may have changed it ("My brother moved"), so the two are only shown together, when asked for."""
    out, later = [], set()
    for record in sorted(facts, key=lambda r: (-r["at"], -r["id"])):
        words, text = set(_terms(record["text"])), record["text"]
        if record["kind"] == "said" and not words & later and LASTING.search(text) and not TIMELY.search(text):
            out.append(record)
        later |= words
    return _newest(out)


def _front(facts, today) -> list[dict]:
    """The records in the system prompt's block: the person's name, then what they said lately (FRONT_DAYS), newest
    first, then what an earlier kernel or the owner wrote down about them, then older lines that stay true (LASTING).
    With no room for all, a line that names a day or a duty (TIMELY) is kept before small talk."""
    named = next((r for r in _newest(facts) if _name_in(r)), None)
    name = [{**named, "kind": "name", "text": NAME_LINE.format(name=_name_in(named))}] if named else []
    rest = [r for r in _newest(facts) if not name or r["text"] != name[0]["text"]]
    noted = [r for r in rest if r["kind"] in ("person", "like")]
    lately = [r for r in rest if r not in noted and _recent(r, today)]
    lasting = _lasting(r for r in rest if not _recent(r, today))
    wanted = [*name, *sorted(lately, key=lambda r: not TIMELY.search(r["text"])), *noted, *lasting]
    shown = _fitting(sorted(wanted, key=lambda r: r["who"] != "owner"), today, MEMORY,
                     BLOCK_CHARS - (0 if name else len(NO_NAME) + 1))
    order = [r["id"] for r in (*lately, *noted, *lasting)]
    return sorted(shown, key=lambda r: (r["kind"] != "name", r["kind"] != "name" and order.index(r["id"])))


def recall(facts, today=None, named: bool = False) -> str:
    """What Sage remembers, for the end of the system prompt: at most BLOCK_CHARS, with the few words that say it knows
    no name, unless one is `named` in the conversation. It is a function of the records and the day, and the records
    change only between conversations, or when the owner forgets or fixes one."""
    shown = _front(facts, today)
    none = "" if named or any(r["kind"] == "name" for r in shown) else "\n" + NO_NAME
    return MEMORY + none + (_apart(shown, today, MEMORY).removeprefix(MEMORY) or "\n" + NOTHING_YET)


def _cosine(a, b) -> float:
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


def _by_meaning(embed, line: str, left, words: list[str]) -> list[str]:
    """`words` (the best by word) and, by turns, the owner lines of `left` nearest `line` by meaning (at least
    MEANING_MIN): at most RECALL_EXTRA different lines. `words` alone when `embed` gives no vectors (it failed).
    ponytail: every line against the asking one in pure Python, about 1 s at MAX_RECORDS with 384-wide vectors;
    a vector index if memory ever holds that much."""
    texts = list(dict.fromkeys(r["text"] for r in left if r["who"] == "owner"))
    vectors = embed([line, *texts]) if texts else None
    if not vectors or vectors[0] is None:
        return words
    near = sorted(((_cosine(vectors[0], v), t) for t, v in zip(texts, vectors[1:]) if v is not None),
                  key=lambda pair: -pair[0])
    near = [t for score, t in near if score >= MEANING_MIN]
    merged = []
    for pair in zip_longest(dict.fromkeys(words), near):
        merged += [t for t in pair if t is not None and t not in merged]
    return merged[:RECALL_EXTRA]


def _recalled(state: Companion, today=None, embed=None) -> str:
    """Records that match the newest line and are not whole in the block, on that line only (like notes), each whole:
    a list is no use cut. With each of the RECALL_EXTRA best go the line that followed it at once (the rest of a list,
    "No, Saturday."), and the newer line most like it, which may correct it: in the block or not, for beside the question
    the old one alone reads as the answer. With no room for the newer one the old one stays away too. Newest first, at
    most RECALL_CHARS.
    They are matched by their own words and those that ask for each other (AKIN), never by the kernel's around them;
    with `embed` (texts -> vectors, None when it fails) also by meaning, and a line said again counts once."""
    if state.turn.text.startswith("["):
        return ""
    # An older line that only fills the block still rides when it is asked for: beside the question it is used.
    shown = {(r["id"], r["text"]) for r in _front(state.facts, today) if r["kind"] != "said" or _recent(r, today)}
    left = [r for r in _newest(state.facts) if (r["id"], r["text"]) not in shown]
    line = OPENERS.sub("", _plain(state.turn.text))  # "Good morning" asks for nothing said about a morning
    if not set(_normal(line).split()) - SMALL:
        return ""
    asked = set(_terms(line))
    query = " ".join([line, *(words for words in AKIN if asked & set(_terms(words)))])
    best = relevant(tuple(r["text"] for r in left), query, RECALL_EXTRA)
    if embed:
        best = _by_meaning(embed, line, left, best)
    found, changed, once = [], {}, set()
    for record in (r for r in left if r["text"] in best):
        if embed and record["text"] in once:
            continue
        once.add(record["text"])
        newer = [r for r in _newest(state.facts) if r["at"] > record["at"] and r["who"] == record["who"]]
        like = relevant(tuple(r["text"] for r in newer), record["text"], 1)
        changed[record["id"]] = next((r for r in newer if r["text"] in like), None)
        unseen = [r for r in newer if r in left]  # and the one most like it that the prompt does not hold yet
        also = relevant(tuple(r["text"] for r in unseen), record["text"], 1)
        found += [*filter(None, [changed[record["id"]]]), record, *(r for r in unseen[-1:] if r["at"] - record["at"] <= NEAR_S),
                  *(r for r in unseen if r["text"] in also)]
    found = _fitting({r["id"]: r for r in found}.values(), today, RECALLED)
    there = {r["id"] for r in found}
    found = [r for r in found if not (newer := changed.get(r["id"])) or newer["id"] in there]
    return "\n\n" + _apart(_newest(found), today, RECALLED) if found else ""


def _record(facts, who: str, kind: str, text: str, at: float, source: int | None) -> dict:
    # ponytail: the id after the highest in use, so the id of a dropped newest record is given again; a counter
    # in the checkpoint if `memory forget 7` ever hits a record made after the list was read.
    return {"id": max((r["id"] for r in facts), default=0) + 1, "who": who, "kind": kind, "text": text, "at": at,
            "from": source}


def _kept(facts, record: dict, source: str = "kernel"):
    """`facts` with `record` added, or put in place of the one with its id, and over MAX_RECORDS the oldest line gone,
    never one that tells a name or that is no quote while another is left. With them the rows to journal: the record's
    `remember`, from `source`, and a `forget` saying why for each one dropped."""
    known = any(r["id"] == record["id"] for r in facts)
    kept = [record if r["id"] == record["id"] else r for r in facts] if known else [*facts, record]
    full = [next((r for r in kept if r["kind"] == "said" and not r.get("name")), kept[0])] if len(kept) > MAX_RECORDS else []
    return tuple(r for r in kept if r not in full), (
        Row("remember", source, None, record), *(Row("forget", "kernel", None, {"id": r["id"], "why": "full"}) for r in full))


def records(facts) -> tuple[dict, ...]:
    """`facts` as records. Before records a fact was its text alone, about nobody in particular and from no
    line (an earlier checkpoint, a bench scenario): each is kept, as the owner's, since only the person's own
    lines were remembered then."""
    return tuple(fact if isinstance(fact, dict) else
                 {"id": n, "who": "owner", "kind": "person", "text": fact, "at": 0.0, "from": None}
                 for n, fact in enumerate(facts, 1))


def _clean(text: str) -> str:
    """`text` on one line, as far as MAX_FACT goes and never half a word."""
    text = " ".join(text.split())
    return text if len(text) <= MAX_FACT else text[:MAX_FACT + 1].rpartition(" ")[0] or text[:MAX_FACT]


def _whose(turn: Turn) -> str:
    """`memorable`, of a turn: the same rule for a line kept past the window as for one that is remembered."""
    return memorable({"text": turn.text, "input": turn.input, "addressed": turn.addressed, "speaker": turn.speaker})


def memorable(body: dict) -> str:
    """Who a journaled `submitted` line may be remembered from: "owner", or "unknown" when the body could not
    tell (no voiceprint enrolled); "" for a line never written to memory: one not said to Sage, a guest's
    (owner, 2026-11-21: a guest lasts one conversation, overheard speech never), the TV's, or one maybe misheard."""
    input = body.get("input") or {}
    if (not body.get("addressed") or body.get("speaker") == "guest" or input.get("media", {}).get("moment")
            or misheard(body["text"], input)):
        return ""
    return "owner" if body.get("speaker") == "owner" else "unknown"


SMALL = frozenset(" ".join((NAME.lower(), *COMMON, *BACKCHANNEL, *FILLER)).split())  # a sentence of these alone tells nothing


def _told(text: str) -> str:
    """`text` without the sentences that tell nothing about the person: a question, an order, a greeting, a remark to
    Sage; "" if none is left. ponytail: patterns over sentences. Small talk about the kettle is a statement like any
    other: it is kept, and gone from the front in FRONT_DAYS."""
    def tells(sentence: str) -> bool:
        bare = OPENERS.sub("", _plain(sentence))
        if sentence.endswith("?") or not set(_normal(bare).split()) - SMALL:
            return False
        return bool(MY_NAME.search(sentence) or TELLS.match(bare)) or not (QUESTION.match(bare) or NOTHING_TOLD.match(bare))
    return " ".join(filter(tells, re.split(r"(?<=[.!?])\s+", " ".join(text.split()))))


def _head(text: str) -> tuple[str, bool]:
    """The name `text` starts with, or "", and whether its first clause holds nothing more. Words with a capital, three
    at most; in lower case (typed, or a recogniser that writes none) at most two, up to a word no name holds."""
    words = re.split(r"[^\w\s'\u2019-]", text.strip(" ,"))[0].split()
    words = list(dropwhile(lambda w: w.lower() in FILLER, words))
    common = STOPWORDS | COMMON | {NAME.lower()}
    name = list(takewhile(lambda w: w[0].isupper(), words[:3])) or list(takewhile(lambda w: w.lower() not in common, words))
    if not name or name[0].lower() in STOPWORDS or not name[0][0].isupper() and len(name) > 2:
        return "", False
    return re.sub(r"['\u2019]s$", "", " ".join(w if w[0].isupper() else w.capitalize() for w in name))[:40], len(name) == len(words)


def _told_name(text: str, before: str = "", reply: str = "", known: bool = True, sure: bool = True) -> str:
    """The person's own name, if `text` tells it, or "". Plainly ("My name is Maya."), or as it counts after the line
    `before` and Sage's `reply` to that: "No, it is Sorrel." when the line before told a name, "Maya." when Sage asked
    for it. "Hi, I'm Maya." counts only while no name is `known`: better missed than "I'm tired" for a name. Not `sure`: also what may be no name,
    "No, it is sorrel." with no capital."""
    if told := [name for found in MY_NAME.finditer(text) if (name := _head(text[found.end():])[0])]:
        return told[-1]
    if not known and (met := MEETS.search(text)):
        return _head(text[met.end():])[0]
    asked = bool(reply) and _LINES["name_unknown"].endswith(reply)  # also as `moved_on` cuts it: "What should I call you?"
    opened = (NAME_GIVEN if asked else NAME_FIXED).match(text) if asked or MY_NAME.search(before) else None
    name, whole = _head(text[opened.end():]) if opened else ("", False)
    if not whole or name in (*DAYS, *MONTHS) or not _told(text) or sure and not asked and name not in text:
        return ""
    return name


def _name_in(record: dict) -> str:
    """The person's name, if the record tells it: worked out when a line is kept, read off any other."""
    if record["kind"] == "said":
        return record.get("name", "")
    before, _, _ = NAME_LINE.partition("{name}")
    return _head(record["text"].removeprefix(before))[0] if record["text"].startswith(before) else _told_name(record["text"])


def _name_of(state: Companion, asking: str) -> str:
    """The name of who is `asking` (owner, guest or unknown), as they told it, "" if they have not: in this
    conversation, else in a record. The owner is never given the name a voice it could not place told, nor a guest
    anything but their own lines."""
    name, before, reply = "", "", ""
    found = next(filter(None, (_name_in(r) for r in _newest(state.facts) if r["who"] == "owner" or asking != "owner")), "")
    if asking != "guest":
        for line in state.earlier:
            name, before = _told_name(line, before, "", bool(found or name)) or name, line
    for x in state.exchanges:
        if x.guest if asking == "guest" else x.who == "owner" or x.who and asking != "owner":
            name, before, reply = _told_name(x.user, before, reply, bool(found or name)) or name, x.user, x.reply
        elif not (x.guest or x.overheard or asking == "guest"):  # half heard: no name is read from it, and "No, it is Sorrel."
            before, reply = x.user, x.reply  # still corrects it
    return name or (found if asking != "guest" else "")


def _pronoun(text: str) -> str:
    """The first pronoun `text` speaks of a person with, if all it has are of one kind (she, he, they), else ""."""
    said = [word for word in re.findall(r"[a-z]+", text.lower()) if word in PRONOUNS]
    return said[0] if len({PRONOUNS[word] for word in said}) == 1 else ""


def _unnamed(word: str, own) -> bool:
    """Whether a word with a capital is no one's name: a day or a month ("Thursdays" too), Sage, or one in `own`."""
    return word in own or word.removesuffix("s") in (*DAYS, *MONTHS, NAME)


def _people(text: str, own) -> dict[str, tuple]:
    """Who `text` speaks of: a name, or a word like "mom" with none, each with its kind (None: any) and the word.
    A name is one after such a word, or with a capital inside a sentence and not after "to", "in" (PLACE): "to Paris".
    ponytail: "Lena called." is missed, as its capital may only start the sentence; "with Paris" is taken for a person."""
    found = {}
    for kin, name in KIN_NAMED.findall(text):
        if not name or not _unnamed(name, own):
            found[name or kin.lower()] = (KIN[kin.lower()], kin.lower())
    for after, name in re.findall(r"(?<!^)(?<![.!?] )(?:\b(\w+) )?\b([A-Z][a-z][\w-]*)", text):
        if name.lower() not in KIN and after.lower() not in PLACE and not _unnamed(name, own):
            found.setdefault(name, (None, ""))
    return found


def _about(text: str, before, own) -> str:
    """Who the pronoun of `text` means, by the lines `before` it: the one person there of its kind, if they have a
    name, else "". Two who may be meant, none, a line with no pronoun, or one that names someone itself: ""."""
    if not (word := _pronoun(text)) or _people(text, own):
        return ""
    seen = {}
    for line in before:
        for who, (kind, kin) in _people(line, own).items():
            seen[who] = (seen.get(who, (None,))[0] or kind, seen.get(who, (None, ""))[1] or kin)
    named = {kin for who, (_, kin) in seen.items() if who != kin}
    fit = [who for who, (kind, kin) in seen.items() if kind in (PRONOUNS[word], None) and not (who == kin and kin in named)]
    return fit[0] if len(fit) == 1 and fit[0] not in KIN else ""


def written(state: Companion, end: int | None, lines):
    """Remember the conversation that closed at journal sequence `end`: `lines`, those said to Sage by no guest, as
    (sequence, who, text, Sage's reply, when it was heard), `who` by `memorable`. One with no `who` was half heard:
    it is never kept, and only tells what "No, it is Sorrel." corrects. Each other is kept as it was said, without the sentences that
    tell nothing (`_told`), so nothing can be made up. Said again, it is kept once, with the new time; a voice the
    body could not place never changes what the owner said. The cursor moves past the conversation: the journal is
    never read again, so what is forgotten cannot come back."""
    if end is None:  # nothing closed after the cursor: the count was stale (a spoken forget jumps the cursor)
        return replace(state, due=0), ()
    facts, rows, before, reply, theirs = state.facts, [], "", "", []
    for sequence, who, text, answer, at in lines:
        if not who:
            before, reply = text, answer
            continue
        known = any(_name_in(r) for r in facts if r["who"] == who)
        name, (before, reply) = _told_name(text, before, reply, known), (text, answer)
        told, earlier = _told(text), [line for whose, line in theirs if whose == who]
        theirs.append((who, text))
        same = next((r for r in facts if r["text"].lower() == told.lower()), None)
        if not told or same and same["who"] == "owner" != who:
            continue
        about = _about(told, earlier, {name, *map(_name_in, facts)} - {""})
        record = {**_record(facts, who, "said", told, at, sequence), **({"name": name} if name else {}),
                  **({"about": about} if about else {}), **({"id": same["id"]} if same else {})}
        facts, kept = _kept(facts, record)
        rows += kept
    return replace(state, facts=facts, cursor=max(state.cursor, end), due=max(0, state.due - 1)), (
        *rows, Row("written", "kernel", None, {"through": end}))


def _ended(text: str) -> str:
    """`text` as a sentence, to be read aloud."""
    return text if text[-1:] in tuple(".!?") else text.rstrip(",;: ") + "."


def _whose_words(record: dict, asking: str) -> str:
    """How a record is read back to who asks: theirs, another voice's when the owner asks, or a note."""
    return _LINES["remembers_note" if record["kind"] != "said" else
                  "remembers_other" if record["who"] != "owner" and asking == "owner" else "remembers_said"]


def remembering(state: Companion, device: str, head: int, cap: int = manifest.MAX_REPLY):
    """The kernel's own answer when `device`'s newest line asks it to forget, what it remembers, or for their name:
    (state, rows, words), no model asked; words "" for any other line. A name it was not told is never guessed ("You're
    Alex, right?", 2026-12-20): it says so and asks. The rest only for a line said to Sage, clearly heard, and
    not by a guest; a forget from any other line changes nothing and is answered that nothing was forgotten, and
    why: the model cannot forget, and may say it did. A guest who asks what it remembers is told it keeps that
    for its person (a short line of the owner's own can score as a guest's, so it asks for it once more). Forgetting drops every record that holds all the words
    named, and lets go of everything said up to now (`head`, the journal's newest row): memory never reads
    it, so what was just said cannot come back as a memory. ponytail: patterns (the character's), English in the
    default file; "forget it" meaning "never mind" costs this conversation's memories, on the side of forgetting."""
    turn = lane(state, device)
    if turn.text.startswith("["):
        return state, (), ""
    plain = " ".join(re.sub(r"[^\w\s']", " ", _plain(turn.text)).split())
    found = FORGETS.search(plain)
    refused = ("kept_aside" if not turn.addressed else "kept_guest" if turn.speaker == "guest"
               else "kept_unclear" if misheard(turn.text, turn.input) else "")
    if not found and refused in ("", "kept_guest") and any(ASKS_NAME.search(_normal(s).replace(" s ", "'s ")) for s in re.split(r"[.!?]", _plain(turn.text))):
        name = _name_of(state, turn.speaker)
        return state, (), _NOTES["name_known"].format(name=name) if name else _LINES[
            "remembers_guest" if turn.speaker == "guest" else "name_unknown"]
    if refused:  # a guest asking what it remembers is told why not, in the kernel's words (the prompt holds none either)
        asks = turn.speaker == "guest" and (ASKS_MEMORY.search(plain) or ASKS_LIKES.search(plain))
        return state, (), _LINES[refused] if found else _LINES["remembers_guest"] if asks else ""
    if found:
        named = set(_terms(" ".join(w for w in (found["what"] or "").split() if w not in FORGET_THAT)))
        gone = [r for r in state.facts if named and named <= set(_terms(f"{r['text']} {NAME_LINE if _name_in(r) else ''}"))]
        rows = tuple(Row("forget", "kernel", turn.turn_id, {"id": r["id"]}) for r in gone) + (
            Row("forget", "kernel", turn.turn_id, {"through": head}),)
        let_go = {_bare(w) for r in gone for name in (_name_in(r), *_names(r["text"])) for w in name.split()}
        state = replace(state, facts=tuple(r for r in state.facts if r not in gone), hushed=tuple(set(state.hushed) - let_go), cursor=max(state.cursor, head), due=0,
                        earlier=(), exchanges=tuple(replace(x, who="") for x in state.exchanges))  # nor kept past the window
        return state, rows, _NOTES["forgot"].format(count=len(gone)) if gone else _LINES["forgot_none"]
    likes = ASKS_LIKES.search(plain)
    if not likes and not ASKS_MEMORY.search(plain):
        return state, (), ""
    # Told only a name, the model made likings up 8 of 8 times (2026-12-21), so it is asked only when one was told
    # in this conversation. ponytail: "What's my favourite colour?" still goes to it, and "I can't stand olives" is missed.
    if likes and any(LIKES.search(said) for said in (*state.earlier, *(x.user for x in state.exchanges if x.who))):
        return state, (), ""
    name = "" if likes else _name_of(state, turn.speaker)
    told = [*([("", _NOTES["name_known"].format(name=name))] if name else ()),
            *((_whose_words(r, turn.speaker), f"\"{_ended(_clean(r['text']))}\"") for r in _newest(state.facts)
              if not likes or LIKES.search(r["text"]) or r["kind"] == "like")]
    if not told:
        return state, (), _LINES["likes_none" if likes else "remembers_none"]

    def aloud(said) -> str:
        more = len(told) - len(said)
        heads = (" ".join((head, *(text for _, text in texts))) for head, texts in groupby(said, lambda one: one[0]))
        return " ".join((*heads, *([_NOTES["remembers_more"].format(count=more)] if more else ()))).strip()
    said = []
    for one in told[:READ_BACK]:
        if len(aloud([*said, one])) > cap:
            break
        said.append(one)
    return state, (), aloud(said)


def amend(state: Companion, op: str, now: float, id: int | None = None, text: str = ""):
    """The owner's own change, from `python -m sage memory`: add a record, edit one's text, or forget one. A
    record the owner edits is the owner's from then on, whoever said it first. ValueError, saying why, when it
    cannot be done."""
    old = next((r for r in state.facts if r["id"] == id), None)
    text = _clean(text)
    if op != "add" and old is None:
        raise ValueError(f"no record {id}")
    if op != "forget" and not text:
        raise ValueError("it needs some text")
    if op == "forget":
        return replace(state, facts=tuple(r for r in state.facts if r is not old)), (Row("forget", "owner", None, {"id": id}),)
    record = ({**old, "who": "owner", "kind": "person", "text": text, "at": now, "name": "", "about": ""} if op == "edit"
              else _record(state.facts, "owner", "person", text, now, None))
    facts, rows = _kept(state.facts, record, "owner")
    return replace(state, facts=facts), rows


def failed(state: Companion, turn_id: str, prompt: CompiledPrompt, reason: str):
    row = Row("failed", "kernel", turn_id, {"prompt": asdict(prompt), "reason": reason})
    if state.turn.turn_id != turn_id or state.turn.status != "active":
        return state, (row,)
    return replace(state, turn=replace(state.turn, status="failed", text="")), (row,)


def restarted(state: Companion):
    def cut(turn: Turn) -> Turn:  # never replayed; its own device must acknowledge it
        return replace(turn, status="unknown") if turn.status == "active" else turn
    return (replace(state, turn=cut(state.turn), lanes=tuple(map(cut, state.lanes))),
            (Row("restarted", "kernel", state.turn.turn_id),))


def _others(state: Companion, turn_id: str, *statuses: str) -> bool:
    """Whether another device's lane holds `turn_id` (in one of `statuses`, if given)."""
    return any(t.turn_id == turn_id and (not statuses or t.status in statuses) for t in state.lanes)


def acknowledge(state: Companion, source: str, turn_id: str):
    state = focus(state, source)
    turn = state.turn
    if turn.turn_id is None or turn_id != turn.turn_id:
        if _others(state, turn_id):
            raise Refused("forbidden", "Only the device that started this turn may acknowledge it.")
        raise Refused("invalid", "That is not the current turn. Acknowledge the turn_id the kernel reports.")
    if turn.status != "unknown":
        return state, ()  # already clear: a retry changes nothing
    return replace(state, turn=replace(turn, status="none", text="")), (Row("acknowledged", source, turn_id),)


def stop(state: Companion, source: str, turn_id: str | None, streaming=()):
    """Cancel running turns and send one stop to each acting device. A stop needs no result.

    A bare stop is the owner's global stop: every running turn, every acting body. A stop naming a turn
    reaches only the sender's own turn and effects (v1.2), so one body's "stop" never freezes another.
    `streaming`: the devices with reply text to play; a running turn's device among them is acting too.
    The stop delivered names the turn it was for, so a body that has begun another does not stop that one.
    """
    if turn_id is not None:
        state = focus(state, source)
    mine = turns(state) if turn_id is None else (state.turn,)
    running = [t for t in mine if t.status == "active" and turn_id in (None, t.turn_id)]
    acting = {effect.target for effect in state.open
              if turn_id is None or (effect.target, effect.turn_id) == (source, turn_id)}
    if turn_id is not None and not running and not acting:
        raise Refused("stale", "That turn of yours is neither running nor being acted on; nothing was stopped.")
    acting |= {t.source for t in running if t.source in streaming}

    def cancel(turn: Turn) -> Turn:
        return replace(turn, status="cancelled", text="") if turn in running else turn
    rows = (Row("stop", source, turn_id),) + tuple(
        Row("stop", "kernel", turn_id, target=target) for target in sorted(acting))
    return replace(state, turn=cancel(state.turn), lanes=tuple(map(cancel, state.lanes))), rows


# Results -----------------------------------------------------------------------------------

def _outcome(status: str, text: str, reason: str) -> str:
    return "" if status == "done" else reason or text or status


def _settle(state: Companion, effect: Open, status: str, text: str = "", reason: str = "") -> Companion:
    def update(exchange: Exchange) -> Exchange:
        if exchange.reply_sequence == effect.sequence and status == "interrupted":
            return replace(exchange, reply=text, interrupted=True)  # memory keeps only what the person heard
        done = " ".join(text.split())[:DONE_TEXT] if status == "done" else ""
        return replace(exchange, calls=tuple(
            replace(call, outcome=_outcome(status, text, reason), done=done) if call.sequence == effect.sequence
            else call for call in exchange.calls))
    open = tuple(o for o in state.open if o is not effect)
    return replace(state, open=open, exchanges=_worth(map(update, state.exchanges), open))


def _lasted(state: Companion, turn_id: str, key: str, duration_ms: int | None) -> Companion:
    """An effect's duration_ms, kept in turn.timing.durations_ms under its sequence (or "reply" while streaming)."""
    if duration_ms is None or turn_id != state.turn.turn_id:
        return state
    durations = {**state.turn.timing.get("durations_ms", {}), key: duration_ms}
    return replace(state, turn=replace(state.turn, timing={**state.turn.timing, "durations_ms": durations}))


def _timed(state: Companion, turn_id: str, timing: dict) -> Companion:
    if timing and turn_id == state.turn.turn_id:
        return replace(state, turn=replace(state.turn, timing={**state.turn.timing, **timing}))
    return state


def report(state: Companion, source: str, effect: dict | None, status: str, text: str | None,
           reason: str | None, timing: dict, duration_ms: int | None = None):
    """A device's result for `effect`, the journal's record of a delivered effect (None if there is none)."""
    if effect is None or effect["kind"] == "stop":
        raise Refused("invalid", "That is not a delivered tool or reply effect. Report the effect's sequence.")
    if effect["target"] != source:
        raise Refused("forbidden", "That effect was delivered to another device; only it may report the result.")
    state = focus(state, source)
    waiting = next((o for o in state.open if o.sequence == effect["sequence"]), None)
    if waiting is None:
        return state, ()  # the first result counted; a retry changes nothing
    state = _timed(_settle(state, waiting, status, text or "", reason or ""), waiting.turn_id, timing)
    state = _lasted(state, waiting.turn_id, str(waiting.sequence), duration_ms)
    body = {"sequence": waiting.sequence, "status": status, "reason": reason, "text": text, "timing": timing,
            "duration_ms": duration_ms}
    return state, (Row("result", source, waiting.turn_id, body),)


def report_turn(state: Companion, source: str, turn_id: str, reply: dict | None, status: str, text: str | None,
                reason: str | None, timing: dict, duration_ms: int | None = None):
    """A result naming a turn: it ends a reply still streaming, or reports that turn's delivered `reply`."""
    state = focus(state, source)
    turn = state.turn
    if turn.turn_id == turn_id and turn.status == "active":
        heard = (text or "") if status == "interrupted" else ""
        mine, rest = _own(state.acts, turn.source)
        exchange = Exchange(turn.text, heard, device=turn.source, interrupted=status == "interrupted", input=_unheard(turn.input),
                            acts=mine, guest=turn.speaker == "guest", overheard=not turn.addressed, who=_whose(turn))
        exchanges = windowed(state.exchanges, exchange)
        state = replace(state, turn=replace(turn, status="interrupted", text=""), acts=rest if heard else state.acts,
                        exchanges=exchanges, earlier=_aside(state.earlier, _gone((*state.exchanges, exchange), exchanges)))
        body = {"turn_id": turn_id, "status": status, "reason": reason, "text": text, "timing": timing,
                "duration_ms": duration_ms}
        # A streaming reply has no sequence yet, so its duration is kept under "reply" (lead).
        return _lasted(_timed(state, turn_id, timing), turn_id, "reply", duration_ms), (Row("result", source, turn_id, body),)
    if reply is not None:
        return report(state, source, reply, status, text, reason, timing, duration_ms)
    if turn.turn_id == turn_id and turn.status == "interrupted":
        return state, ()  # already ended by its first result
    if _others(state, turn_id, "active"):
        raise Refused("forbidden", "Only the device that started this turn may report its reply.")
    raise Refused("invalid", "No reply of yours is streaming or delivered for that turn_id.")


def sweep(state: Companion, now: float):
    """Fail every effect still without a result past its deadline: max_s + GRACE_S, or a reply's 30 s."""
    rows = []
    for effect in state.open:
        if effect.deadline is not None and now > effect.deadline:
            state = _settle(state, effect, "failed", reason="timeout")
            rows.append(Row("result", "kernel", effect.turn_id,
                            {"sequence": effect.sequence, "status": "failed", "reason": "timeout"}))
    return state, tuple(rows)


# Checkpoint --------------------------------------------------------------------------------

def encode(state: Companion) -> dict:
    return asdict(state)


def _call(data: dict) -> Call:
    """A call from a checkpoint. Before failure-only reports, outcomes read "<name>: <status>" and kept "done"."""
    outcome = data["outcome"].removeprefix(data["name"] + ": ")
    return Call(**{**data, "outcome": "" if outcome == "done" else outcome})


def decode(data: dict) -> Companion:
    # ponytail: formats are migrated here by shape; add a checkpoint version the next time one changes.
    # Before 0.2.0 an exchange also kept `repeat` (hidden from the model); it is dropped.
    open = tuple(Open(**o) for o in data["open"])
    return Companion(
        turn=Turn(**data["turn"]),
        exchanges=_worth((Exchange(**{**{k: v for k, v in x.items() if k != "repeat"},
                                      "calls": tuple(map(_call, x["calls"])),
                                      "acts": tuple(Act(**a) for a in x.get("acts", ()))}) for x in data["exchanges"]),
                         open),  # once, every turn answered with no words was kept
        open=open, quiet_until=data.get("quiet_until"),
        facts=records(data.get("facts", ())), topic=data.get("topic", ""), notes=tuple(data.get("notes", ())),
        notes_idle=data.get("notes_idle", 0), notes_guest=data.get("notes_guest", False),
        acts=tuple(Act(**a) for a in data.get("acts", ())),
        lanes=tuple(Turn(**t) for t in data.get("lanes", ())),  # none before v1.2: one lane, `turn`
        spoke_at=data.get("spoke_at"), said=data.get("said", 0), due=data.get("due", 0), cursor=data.get("cursor", 0),
        earlier=tuple(data.get("earlier", ())), hushed=tuple(data.get("hushed", ())))
