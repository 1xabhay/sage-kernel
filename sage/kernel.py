"""The kernel: applies the pure policy under one lock, journals each step, and runs decisions.

Devices reach it through an adapter (sage/adapters/http.py). The decision provider is a callable
`decide(prompt, heard) -> answer`: it calls `heard(piece)` with each piece of the model's raw
JSON answer as it streams, and returns the whole answer.
"""

import json
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, tzinfo

from sage import disposition, manifest, move, policy, speech
from sage.journal import Journal
from sage.policy import CompiledPrompt, Refused

PROTOCOLS = (1,)
MAX_WAIT_S = 25.0
MIN_CONFIDENCE = 0.5  # a seen edge below this is journaled but is no arrival (lead, 2026-10-20)
NOTHING = {"senses": (), "tools": ()}
# What this kernel serves beyond v1's core, so a device can degrade gracefully instead of probing (v1.1).
FEATURES = ("acted", "body", "done_text", "health", "input", "move", "notes", "parts", "presence", "saw", "search")

Decide = Callable[[CompiledPrompt, Callable[[str], None]], str]


class Abandoned(Exception):
    """Raised from a model call's stream once its turn is no longer running, so the call ends early."""


class Guarded(Exception):
    """Raised from a model call's stream once a guard will surely reject its answer, so the retry starts at once."""


class _Exact(Exception):
    """An answer the kernel knows exactly (the time): it skips the model and its guards."""

    def __init__(self, output: str):
        super().__init__(output)
        self.output = output


class Kernel:
    def __init__(self, journal: Journal, decide: Decide, fresh_s: float = 10.0, clock=time.time,
                 timings: disposition.Timings = disposition.DEFAULT, warm: Decide | None = None,
                 tz: tzinfo | None = None, place: str = "",
                 search: Callable[[str], list[str]] | None = None, idle_s: float = policy.SESSION_IDLE_S,
                 remembers: bool = True, embed: Callable | None = None):
        self.journal, self.decide, self.fresh_s, self.clock = journal, decide, fresh_s, clock
        self.tz, self.place = tz, place  # the person's zone (None: this machine's) and where they are, if said
        self.warm = warm  # a one-token call that fills the model server's prompt cache; None: never warm
        self.search = search  # query -> passages, bounded by its own timeout; None: the web is never asked
        self.idle_s, self.remembers = idle_s, remembers
        self.embed = embed  # texts -> vectors, for lines that ride by meaning; None: by word alone
        # Presence is not kept across restarts, so the first seen after one is an arrival; quiet is kept.
        self.timings = timings
        self.disposition = disposition.Disposition(quiet_until=journal.state.quiet_until)
        self.seen_by: str | None = None  # the device that most recently saw the person
        self.greet_for: str | None = None  # a greeting waiting for the body to be free
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.manifests: dict[str, dict] = {}  # declared again on every hello; never kept across restarts
        self.buckets: dict[str, tuple[float, float]] = {}
        self.written: dict[str, str] = {}  # per device, what may be said of its running turn's reply; never journaled
        self.held: dict[str, str] = {}  # per device, the search offered on its last line (`policy.asked_web`); never kept
        # The body the conversation is on, once someone said "move to the robot" (sage/move.py); None: never moved,
        # and every body is answered as before. Never kept across restarts.
        self.active: str | None = None
        self.polled: dict[str, float] = {}  # per device, when its last poll for effects ended; inf while one waits
        with self.lock:
            self._commit(*policy.restarted(journal.state))

    @property
    def state(self) -> policy.Companion:
        """The state every step starts from, with what the owner's `python -m sage memory` changed meanwhile.
        Under the lock: a refresh between another thread's commit and its bookkeeping set the head back."""
        with self.lock:
            self.journal.refresh()
            return self.journal.state

    def local(self) -> datetime:
        """Now, in the person's zone."""
        return datetime.fromtimestamp(self.clock(), self.tz) if self.tz else datetime.fromtimestamp(self.clock()).astimezone()

    def _when(self) -> str:
        return policy.situation(self.local(), self.place)

    def _commit(self, state, rows) -> None:
        if rows:
            if not self.remembers:  # memory is off: each commit reads past all said so far, so it is never read later
                state = replace(state, due=0, cursor=self.journal.head + len(rows),
                                hushed=state.hushed if state.spoke_at is not None else ())
            self.journal.append(rows, state, self.clock())
            self.changed.notify_all()
        self.written = {device: said for device, said in self.written.items()
                        if policy.lane(state, device).status == "active"}

    def _running(self) -> bool:
        return any(turn.status == "active" for turn in policy.turns(self.state))

    def view(self, source: str) -> dict:
        """This device's current turn: each device has a lane of its own (v1.2)."""
        turn = policy.lane(self.state, source)
        if turn.turn_id is None:
            return {}
        return {"turn": {"turn_id": turn.turn_id, "run_status": turn.status,
                         **({"timing": turn.timing} if turn.timing else {})}}

    def hello(self, source: str, data: dict) -> dict:
        protocols = data.get("protocols")
        if not isinstance(protocols, list) or set(data) - {"protocols", "manifest"}:
            raise Refused("invalid", "Send protocols (a list of versions) and manifest (an object)")
        common = [version for version in PROTOCOLS if version in protocols]
        if not common:
            raise Refused("protocol_mismatch", "Use a protocol version this kernel supports",
                          supported=list(PROTOCOLS))
        try:
            declared = manifest.check_manifest(data.get("manifest", {}))
        except ValueError as error:
            raise Refused("invalid", str(error)) from None
        with self.lock:
            # First seen, or a new body: a new system prompt, cold in the model server's cache.
            if self.warm and self.manifests.get(source) != declared and not self._running():
                threading.Thread(target=self._warm, args=(source,), daemon=True).start()
            self.manifests[source] = declared
            return {"protocol": max(common), "sequence": self.journal.head, "features": list(FEATURES)}

    @staticmethod
    def health() -> dict:
        """Answering at all is the health: ponytail: no journal or model check, add one when a device acts on it."""
        return {"ok": True, "protocol": max(PROTOCOLS), "features": list(FEATURES)}

    def _warm(self, source: str) -> None:
        """Prefill this device's next prompt (its system prompt and history) into the model server's cache,
        so its next turn skips the re-read: ~6 s cold after a hello, ~150 ms after a reply, ~600 ms after a trim,
        the whole history after a new fact. Never while a turn runs; abandoned when one starts.
        ponytail: Ollama runs one call at a time, so a turn arriving mid-prefill queues behind it; that prefill
        is the turn's own prefix, so it costs only the empty newest line and one token (~0.1 s). Close the
        socket if that changes."""
        def heard(piece: str) -> None:
            with self.lock:
                if self._running():
                    raise Abandoned(source)

        with self.lock:
            if self._running():
                return
            prompt = policy.compile_prompt(self.state, source, self.manifests[source], self.local(), self.embed)
        started = time.monotonic()
        try:
            self.warm(prompt, heard)
        except Abandoned:
            return
        except Exception as caught:  # noqa: BLE001 -- a failed warm-up costs only the prefill it meant to save
            print(f"sage: could not warm the model for {source}: {caught}", file=sys.stderr)
            return
        print(f"sage: warmed the model for {source} in {time.monotonic() - started:.1f} s", file=sys.stderr)

    def _remember(self) -> bool:
        """Read every closed conversation into memory, once none is open: no model, a moment. Whether it changed."""
        before = self.state.facts
        while self.state.due and self.state.spoke_at is None:
            end, said = self.journal.session(self.state.cursor)
            state, rows = policy.written(self.state, end, [
                (sequence, who, body["text"], reply, at) for sequence, body, reply, at in said
                if (who := policy.memorable(body)) or body.get("addressed") and body.get("speaker") != "guest"])
            if not rows:  # the count was stale: kept with the next commit
                self.journal.state = state
            self._commit(state, rows)
        return self.state.facts != before

    def event(self, source: str, data: dict, addressed: bool = False, speaker: str = "unknown") -> dict:
        """`addressed`, `speaker`: the body's marks on a submitted line (the Sage-Addressed and Sage-Speaker
        headers, PROTOCOL.md §3); they mean nothing on any other event."""
        with self.lock:
            if data.get("kind") != "stop":  # a body can always be stopped
                allowed, self.buckets[source], retry_after = policy.take(self.buckets.get(source), time.monotonic())
                if not allowed:
                    raise Refused("rate_limited", f"Too many events from this device. Wait {retry_after} s.",
                                  retry_after=retry_after)
            kind = policy.check_event(data)
            exact = self._move(source, data) if kind == "submitted" else ""
            if kind == "submitted":  # a long quiet ended the last conversation: remembered before this line is answered
                self._commit(*policy.rest(self.state, self.clock(), self.idle_s))
                self._remember()
            state, rows = policy.sweep(self.state, self.clock())
            turn_id, text, timing = data.get("turn_id"), data.get("text"), policy.check_timing(data.get("timing"))
            status, reason = data.get("status"), data.get("reason")
            if kind == "submitted":
                state, more = policy.submit(state, source, turn_id, text, timing, self.journal.seen(source, turn_id),
                                            data.get("input"), when=self._when(), addressed=addressed,
                                            speaker=speaker, now=self.clock())
                if more:  # the person spoke to the kernel: it may start or end quiet
                    self.disposition, _ = disposition.step(self.disposition, "spoke", self.clock(), text, self.timings)
                    state = replace(state, quiet_until=self.disposition.quiet_until)
            elif kind == "presence":
                more = (policy.Row("presence", source, None, {"state": data["state"], "confidence": data["confidence"]}),)
            elif kind == "acted":
                state, more = policy.act(state, source, data)
            elif kind == "notes":
                state, more = policy.take_notes(state, source, data["topic"], data["passages"])
            elif kind == "stop":
                streaming = {device for device, said in self.written.items() if said}
                state, more = policy.stop(state, source, turn_id, streaming=streaming)
            elif kind == "acknowledged":
                state, more = policy.acknowledge(state, source, turn_id)
            elif kind == "result" and "sequence" in data:
                state, more = policy.report(state, source, self.journal.effect(data["sequence"]),
                                            status, text, reason, timing, data.get("duration_ms"))
            elif kind == "result":
                state, more = policy.report_turn(state, source, turn_id, self.journal.reply_of(source, turn_id),
                                                 status, text, reason, timing, data.get("duration_ms"))
            else:
                more = (policy.Row(kind, source),)
            self._commit(state, rows + more)
            if kind == "presence":
                self._presence(source, data["state"], data["confidence"])
            if kind == "submitted" and more:
                declared = self.manifests.get(source, NOTHING)
                prompt = policy.compile_prompt(state, source, declared, self.local(), self.embed)
                # A body may say its lines never go to the web (manifest.search false): a notebook's file stays.
                web = self.search and declared.get("search", True) and not exact  # nor a move line: the kernel's own
                known = tuple(record["text"] for record in state.facts)
                query = policy.needs_search(text, data.get("input"), known, frozenset(state.hushed)) if web else ""
                query, self.held[source] = policy.asked_web(policy.lane(state, source), query, self.held.get(source, ""))
                prompt = policy.offering(prompt) if self.held[source] else prompt
                threading.Thread(target=self._think, args=(source, turn_id, prompt, declared, query, exact),
                                 daemon=True).start()
            return {"sequence": self.journal.head, **self.view(source)}

    def _move(self, source: str, data: dict) -> str:
        """A line that asks to move to a body ("move to the robot", sage/move.py), from any body: the conversation
        is on that body from now, which says so in a turn of the kernel's own, and the line itself is refused
        `moved`, so the body that heard it stays silent. A second copy of the line, from the other body that heard
        it, is refused the same way and nothing is said twice. A target that stopped polling is not moved to: ""
        is returned for any other line, and for this one what the asking body says instead, in its own turn.
        Once moved, a spoken line from any other body is refused `moved` too; a typed line is answered as before."""
        target = move.move_to(data["text"], move.names(self.manifests))
        if not target:
            if self.active in (None, source) or (data.get("input") or {}).get("medium") == "text":
                return ""
            raise Refused("moved", f"The conversation is on {self.active} now. Drop this turn; do not retry.")
        if target != self.active:
            # ponytail: a body that died inside a long poll looks reachable until that poll ends (at most 25 s).
            if self.clock() - self.polled.get(target, float("-inf")) > move.REACH_S:
                return move.unreachable(self.manifests[target])
            turn_id = "kernel-" + uuid.uuid4().hex
            self._commit(*move.start(self.state, target, turn_id, source, data["text"], when=self._when()))
            self.active, declared = target, self.manifests[target]
            prompt = policy.compile_prompt(self.state, target, declared, self.local(), self.embed)
            threading.Thread(target=self._think, args=(target, turn_id, prompt, declared, "", move.arrived(declared)),
                             daemon=True).start()
        raise Refused("moved", f"The conversation is on {target} now. Drop this turn; do not retry.")

    def _presence(self, source: str, edge: str, confidence: float) -> None:
        if edge == "seen" and confidence < MIN_CONFIDENCE:
            return
        self.disposition, out = disposition.step(self.disposition, edge, self.clock(), t=self.timings)
        if edge == "seen":
            self.seen_by = source
            self.greet_for = source if "greet" in out else self.greet_for
        elif self.greet_for == source:
            self.greet_for = None  # gone again before the greeting could start

    def tick(self) -> None:
        """Start a greeting or a nudge if one is due and its body is free: no turn of its own running, not acting."""
        with self.lock:
            state, rows = policy.rest(self.state, self.clock(), self.idle_s)
            self._commit(state, rows)
            if self._remember() and self.warm:  # a new system prompt, cold in the model server's cache
                for source in self.manifests:
                    threading.Thread(target=self._warm, args=(source,), daemon=True).start()
            state = self.state
            due = self.greet_for or self.seen_by  # the body a greeting or nudge would go to waits on its own lane
            if self.active and due and due != self.active:  # the conversation moved to another body: this one is silent
                self.greet_for = None
                return
            if due and (policy.lane(state, due).status in ("active", "unknown") or self.written.get(due)
                        or any(effect.target == due for effect in state.open)):
                return
            now = self.clock()
            if disposition.state(self.disposition, now, self.timings) == "quiet":
                self.greet_for = None
                return
            if self.greet_for:
                device, reason, self.greet_for = self.greet_for, "greet", None
            else:
                self.disposition, out = disposition.step(self.disposition, "tick", now, t=self.timings)
                if "nudge" not in out or self.seen_by is None:
                    return
                device, reason = self.seen_by, "nudge"
            turn_id = "kernel-" + uuid.uuid4().hex
            state, rows = policy.start_proactive(state, device, turn_id, reason, when=self._when())
            self._commit(state, rows)
            declared = self.manifests.get(device, NOTHING)
            prompt = policy.compile_prompt(state, device, declared, self.local(), self.embed)
            threading.Thread(target=self._think, args=(device, turn_id, prompt, declared), daemon=True).start()

    def ticking(self, every: float = 0.25) -> None:
        while True:
            time.sleep(every)
            try:
                self.tick()
            except (OSError, sqlite3.Error) as caught:
                print(f"sage: could not start a proactive turn: {caught}", file=sys.stderr)

    def _ask(self, source: str, turn_id: str, prompt: CompiledPrompt, declared: dict, recent, again=(), cut=True) -> str:
        """One model call. Its reply streams as it decodes, held back while it could repeat one of `recent`
        or opens with what could be a claim of a sense the body lacks, and without the sentences that go round
        a loop `again` (policy.repairs). With `cut`, a held-back answer a guard will surely reject ends the
        call there, and the answer so far is returned."""
        labels, names, senses = manifest.labels(declared["tools"]), self._names(declared), declared["senses"]
        pieces = []

        def heard(piece: str) -> None:
            with self.lock:  # stopped or replaced: end the call, or the model server serves it to the end first
                turn = policy.lane(self.state, source)
                if turn.turn_id != turn_id or turn.status != "active":
                    raise Abandoned(turn_id)
            pieces.append(piece)
            reply, closed = speech.partial_reply("".join(pieces))
            reply = (speech.whole_sentences if closed else speech.near_cap)(reply, prompt.max_reply)
            # Never a trailing space: the final reply is trimmed, and what streams must be its prefix.
            said = policy.moved_on(speech.speakable(reply, labels, closed, names).rstrip(), again, closed)
            if (policy.may_repeat(recent, said) or (closed and policy.repeats(recent, said))
                    or policy.may_claim(said, senses) or policy.may_deny(said, declared.get("parts", ()))):
                # Certain only on whole words: a last word still streaming may grow ("see" into "seem").
                sure = said if closed else said.rpartition(" ")[0]
                if cut and not self._streamed(source) and (policy.claims_life(sure) or policy.false_senses(sure, senses)):
                    raise Guarded(turn_id)
                return
            with self.lock:
                turn, written = policy.lane(self.state, source), self.written.get(source, "")
                if (turn.turn_id == turn_id and turn.status == "active" and len(said) > len(written)
                        and said.startswith(written)):
                    self.written[source] = said
                    self.changed.notify_all()
        try:
            return self.decide(prompt, heard)
        except Guarded:
            return "".join(pieces)

    @staticmethod
    def _names(declared: dict) -> tuple[str, ...]:
        return tuple(tool["name"] for tool in declared["tools"])

    def _said(self, output: str, declared: dict, again=()) -> str:
        return policy.moved_on(speech.speakable(speech.parse_output(output)[0], manifest.labels(declared["tools"]), True,
                                                self._names(declared)), again)

    def _streamed(self, source: str) -> str:
        with self.lock:
            return self.written.get(source, "")

    def _reject(self, source: str, turn_id: str, prompt: CompiledPrompt, output: str, reason: str) -> None:
        with self.lock:
            self._commit(self.state, policy.rejected(policy.focus(self.state, source), turn_id, prompt, output, reason))

    def _look_up(self, source: str, turn_id: str, query: str, declared: dict) -> CompiledPrompt | None:
        """Ask the web, then journal what it said as notes for this turn: the prompt to answer from, or None
        if nothing came back. Raises Abandoned if the turn was stopped meanwhile."""
        try:
            passages = [p for p in self.search(query) if p.strip()][:policy.NOTES_SHOWN + 1]
        except Exception as caught:  # noqa: BLE001 -- the web is a help, never a reason to fail the turn
            print(f"sage: could not search the web: {caught}", file=sys.stderr)
            passages = []
        with self.lock:
            turn = policy.lane(self.state, source)
            if turn.turn_id != turn_id or turn.status != "active":
                raise Abandoned(turn_id)
            if not passages:
                return None
            state, rows = policy.take_notes(policy.focus(self.state, source), source, query[:200],
                                            [p[:600] for p in passages], guest=turn.speaker == "guest")
            self._commit(state, rows)
            return policy.compile_prompt(self.state, source, declared, self.local(), self.embed)

    def _think(self, source: str, turn_id: str, prompt: CompiledPrompt, declared: dict, query: str = "",
               exact: str = "") -> None:
        """`exact`: the kernel's own sentence for this turn (a move, sage/move.py): said word for word, no model."""
        senses = declared["senses"]
        with self.lock:
            turn = policy.lane(self.state, source)
            crisis = policy.crisis_answer(turn.text, turn.input)
        try:
            prompt = (self._look_up(source, turn_id, query, declared) if query else None) or prompt
        except Abandoned:
            return
        with self.lock:
            turn = policy.lane(self.state, source)
            line, words = turn.text, policy.needs_words(turn.text, turn.input)
            # Asked what it just said, saying it again is the honest answer; so is the same answer to a question
            # asked again. Only where silence would do is a repeat left unsaid.
            recent = () if words or policy.asks_to_repeat(line) else policy.recent_replies(self.state, source)
            again = policy.repairs(self.state, source)
            quiet = policy.move_only(self.state, source, declared["tools"])
            # "Forget that", "what do you remember": the kernel's own, exact, and done before any model could err.
            state, rows, memory = policy.remembering(policy.focus(self.state, source), source, self.journal.head,
                                                     prompt.max_reply)
            self._commit(state, rows)
        try:
            if crisis:  # before everything: never the model's own words
                raise _Exact(json.dumps({"reply": crisis}))
            if exact:
                raise _Exact(json.dumps({"reply": exact}))
            if memory:
                raise _Exact(json.dumps({"reply": memory}))
            if exact := policy.clock_answer(line, self.local()):  # never guessed by the model
                raise _Exact(json.dumps({"reply": exact}))
            if part := policy.part_answer(line, declared.get("parts", ())):  # its body's own sentence, never a guess
                raise _Exact(json.dumps({"reply": part}))
            if quiet:  # nothing to answer: a move, and the model is not asked
                raise _Exact(quiet)
            # A guard retries only while the device has heard nothing of the answer: a retry is new words, and
            # what already streamed must stay the reply's start. Past that, the answer stands (`decided` repairs
            # a claim), rather than a second call whose answer is then cut back to the streamed piece.
            output = self._ask(source, turn_id, prompt, declared, recent, again)
            if policy.repeats(recent, self._said(output, declared, again)) and not self._streamed(source):
                # Its move alone, never a second call: asked again, the model paraphrased itself, 373 times in
                # 96 h, each a slower turn and one more wording of the same sentence in its context (journal 11-20).
                self._reject(source, turn_id, prompt, output, "repeat of a recent reply")
                output = policy.wordless(output)
            if ((claimed := policy.false_senses(self._said(output, declared), senses))  # retried once, then fixed
                    and not self._streamed(source)):
                self._reject(source, turn_id, prompt, output, "claims a sense this body lacks: " + ", ".join(claimed))
                prompt = policy.retry_prompt(prompt, policy.sense_note(claimed))
                output = self._ask(source, turn_id, prompt, declared, (), again, cut=False)  # no guard after it
            if policy.claims_life(self._said(output, declared)) and not self._streamed(source):  # likewise
                self._reject(source, turn_id, prompt, output, "claims to be alive or to have feelings")
                prompt = policy.retry_prompt(prompt, policy.ALIVE_NOTE)
                output = self._ask(source, turn_id, prompt, declared, (), again, cut=False)
            if not self._said(output, declared, again) and words and not self._streamed(source):  # retried once, then `decided` speaks
                self._reject(source, turn_id, prompt, output, "silent on a line that needs words")
                prompt = policy.retry_prompt(prompt, policy.NEEDS_WORDS)
                output = self._ask(source, turn_id, prompt, declared, (), again, cut=False)
            error = ""
        except _Exact as answer:
            output, error = answer.output, ""
        except Abandoned:
            return  # stopped meanwhile: the stop is journaled, and nothing is delivered
        except Exception as caught:  # noqa: BLE001 -- any provider or journal failure frees the turn
            output, error = "", f"{type(caught).__name__}: {caught}"[:500]
        with self.lock:
            state = policy.focus(self.state, source)
            if error:
                state, rows = policy.failed(state, turn_id, prompt, error)
            else:
                state, rows = policy.decided(state, turn_id, prompt, output, declared["tools"],
                                             self.journal.head + 1, self.clock(), senses=senses,
                                             streamed=self.written.get(source, ""), parts=declared.get("parts", ()),
                                             model_timing=getattr(output, "timing", None))
            try:
                self._commit(state, rows)
            except (OSError, sqlite3.Error) as caught:
                print(f"sage: could not journal the outcome of {turn_id}: {caught}", file=sys.stderr)
                return
            if self.warm and not error and source in self.manifests:  # while the body speaks the reply
                threading.Thread(target=self._warm, args=(source,), daemon=True).start()

    def effects(self, source: str, since: int, wait: float, offset: int) -> dict:
        def grew() -> bool:
            return policy.lane(self.state, source).status == "active" and len(self.written.get(source, "")) > offset

        with self.changed:
            if since > self.journal.head:
                raise Refused("reset", "Your cursor is beyond the journal. Fetch again from sequence.",
                              sequence=self.journal.head)
            self.polled[source] = float("inf")  # a body that waits here is reachable (`_move`)
            try:
                self.changed.wait_for(lambda: self.journal.head > since or grew(), min(max(wait, 0.0), MAX_WAIT_S))
            finally:
                self.polled[source] = self.clock()
            head, view = self.journal.head, self.view(source)
            delta = ({"kind": "reply_delta", "turn_id": policy.lane(self.state, source).turn_id, "offset": offset,
                      "text": self.written[source][offset:]} if grew() else None)
        effects = self.journal.deliveries(source, since, head, self.clock(), self.fresh_s)
        return {"sequence": head, "effects": effects + ([delta] if delta else []), **view}
