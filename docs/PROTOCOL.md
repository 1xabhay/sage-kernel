# Device protocol v1 (Draft)

v1 is [v0](PROTOCOL-v0.md), which runs in production today, plus only what
Milestone 1 needs (BLUEPRINT §2): tools shaped like MCP, a result per effect,
Stop delivered to the device that is acting, streamed reply pieces, timing
reported by the device, a per-device event rate limit, and coded errors.
Each rule marked **Decided** records who decided it (owner or lead) on
2026-10-20; lead decisions stand until the owner says otherwise.
`conformance/` checks every rule on this page, over HTTP only. It runs in
Docker on Python 3.12 (owner).

## Status and versioning

**Status: Draft.** v1 is not frozen yet: any rule on this page may still
change, and every change is recorded in [CHANGELOG.md](../CHANGELOG.md).
§9 is a draft within the draft. v0 ([PROTOCOL-v0.md](PROTOCOL-v0.md)) is
superseded; a v1 kernel does not serve it.

**v1.1** (lead, 2026-10-25) is v1 plus only additive changes: the `acted`
event (§3), `submitted.input` (§3), `features` in the `hello` answer and
`GET /v1/health` (§1). It is still protocol `1` on the wire; a device learns
what a kernel serves from `features`, and a v1 device that sends none of it is
unaffected.

**v1.2** (lead, 2026-10-25) gives each device a turn lane of its own (§3, §5,
§7): one memory and identity, but `busy`, `unknown_pending` and a named `stop`
are per device. Still protocol `1`, and a device alone with the kernel sees no
change. With two or more devices, exactly two things differ from v1.1: a
device is no longer refused `busy` (or `unknown_pending`) because of another
device's turn, and a `stop` naming another device's `turn_id` is `409 stale`
instead of stopping it. A bare `stop` still stops every body. No device sends
the second today (the Reachy voice app names only its own turns).

**v1.3** (owner, 2026-12-19) answers one sentence once when two bodies hear it
(§3, §7): the second body to submit the same spoken line is refused
`409 duplicate`. Still protocol `1`. A device alone with the kernel, a typed
line and a line with no `input` see no change.

**Versions.** A protocol version is an integer. It is in every route
(`/v1/...`), and a device and the kernel agree on one in `hello`: the device
lists the versions it speaks in `protocols`, the kernel answers with the one it
picked, or `426 protocol_mismatch` with the versions it `supported` (§7).

**Lifecycle**, after the revision states of the
[Model Context Protocol](https://modelcontextprotocol.io/specification/versioning):

- **Draft:** in progress; breaking changes allowed, each one in the changelog.
- **Stable:** frozen. It changes only by clarifications and fixes that keep
  every conforming kernel and device conforming; anything else is a new
  version. Freezing v1 is an owner decision ([DECISIONS.md](DECISIONS.md)).
- **Deprecated:** still served and still in the suite, with a migration note
  and a removal date in the changelog.
- **Final:** no longer served by the reference kernel; the page stays as it was.

**Compatibility.** The conformance suite in `conformance/` is the definition
of the protocol in code. A kernel conforms to v1 when the unchanged suite
passes against it:

```sh
SAGE_KERNEL_CMD="/path/to/your-kernel" make conformance
```

It may then say "conforms to Sage device protocol v1 (Draft), conformance
suite at commit `<sha>`" (or at a release tag, once there are releases),
naming the suite's commit because a Draft can still change. A partial pass is
not conformance. A body is checked from its own side by
`make conformance-device` (`conformance/test_device.py`), which runs the body
named by `SAGE_DEVICE_CMD` against this kernel: lines go in on its stdin and
what it shows comes out on its stdout. It covers hello, the token, one turn,
its result, the cursor and a kernel restart; tools, Stop and stale replies are
not in it yet, and for those a device relies on the rules in §8.

## 1. Transport and identity (unchanged from v0)

The device listener binds to `SAGE_DEVICE_BIND:SAGE_DEVICE_PORT` (default
`127.0.0.1:8766`) and starts only when `SAGE_DEVICES="reachy=<token>,mock=<token>"`
is set. Issuing a token is the owner's consent: that device's manifest is
trusted as declared. The kernel never names a device type.

**Adding a body without a restart** (lead, 2026-10-25). `SAGE_DEVICES_FILE`
optionally names a file of more `name=token` entries, one per line or
comma-separated, `#` starting a comment. The kernel checks the file on every
request and re-reads it when it changes, so a token added there is accepted
and a token removed is refused from the next request on; turns in flight carry
on. A file that does not parse (or cannot be read) keeps the tokens already in
use and the kernel logs why; a missing file holds no tokens. `SAGE_DEVICES`
itself is read once, at start; a name or token may appear only once across both.
Write the file whole and rename it into place, so the kernel never reads half of it.

Every request carries `Authorization: Bearer <token>`. The kernel derives the
device from the token; a body that names a `source` is refused. JSON bodies are
at most 131072 bytes (notes, §10, carry a document). Unknown query parameters are ignored. The version is in the
path: v1 routes start with `/v1/`.

**A body in a browser** (v1.4). A web page can be a body only when the owner
names its origin: `SAGE_ORIGINS=https://notebook.example` (exact origins,
comma-separated: scheme, host and port, no path, never `*`; unset: no page). The kernel then
answers that page's preflight (`OPTIONS`, 204, with
`Access-Control-Allow-Methods: GET, POST` and
`Access-Control-Allow-Headers: Authorization, Content-Type`) and adds
`Access-Control-Allow-Origin: <that origin>` and `Vary: Origin` to its
answers. A request that names any other `Origin` gets 403 with no body and no
permission header, before its token is read. A request with no `Origin`, as
every body that is not a page sends, is unchanged. The page still needs a
device token.

| Route | Body / query | Success |
| --- | --- | --- |
| `POST /v1/hello` | `{"protocols": [1], "manifest": {...}}` | `{"protocol": 1, "sequence": N, "features": [...]}` |
| `POST /v1/events` | `{"kind", ...}` (§3) | `{"sequence": N, "turn": {...}?}` |
| `GET /v1/effects?since=N&wait=S&offset=M` | — | `{"sequence": N, "effects": [...], "turn": {...}?}` |
| `GET /v1/health` | — | `{"ok": true, "protocol": 1, "features": [...]}` |

`sequence` is the journal's own sequence number. It only increases, across
restarts too. `turn` is `{"turn_id", "run_status", "timing"?}`: this device's
own latest turn (v1.2: each device has its own), and appears once it has one.

**Features** (v1.1) name what the kernel serves beyond v1's core, so a device
degrades gracefully instead of probing with `invalid`: `acted`, `body`,
`done_text`, `health`, `input`, `move`, `notes`, `parts`, `presence`, `saw`, `search`. A device ignores names it
does not know; a kernel without `features` is v1.

**Health** (v1.1) changes nothing and is never rate-limited. `ok` is true when
the kernel answers; it checks neither the journal nor the model. It needs a
device token like every other route: the listener may bind a LAN address, and
an open route would tell anyone there which kernel runs and what it serves,
while a stranger learns no more than a `401`, which already says the kernel is
up. A supervisor with no token can treat that `401` as alive.

**Decided (lead):** a v1 kernel does not serve `/v0`.
**Decided (lead, 2026-10-25):** health needs a token (above).

## 2. Hello and the manifest: tools shaped like MCP

```json
{"senses": ["speech"],
 "tools": [{"name": "emote",
            "description": "Show a feeling with the body, just before speaking.",
            "inputSchema": {"type": "object",
                            "properties": {"name": {"enum": ["cheerful1", "sad1"]}},
                            "required": ["name"]},
            "max_s": 3, "interruptible": true}]}
```

A tool is what MCP's `tools/list` returns (`name`, `description`,
`inputSchema`, a JSON Schema object) plus two optional kernel fields: `max_s`,
the longest the body may take to perform it (no `max_s`, no timeout), and
`interruptible`, whether Stop can cut it short. Names match `[a-z][a-z0-9_]{0,63}`; `reply`, `reply_delta` and
`stop` are reserved. At most 64 tools. A malformed manifest is refused with
`invalid`. Replies are not a tool: every device receives the replies to its
own turns.

**Body.** A manifest may also carry `body`, the body's own description in at
most 300 characters: its parts, including any it cannot use yet, such as a
camera not connected (`"body": "A Reachy Mini: a head that turns, two
antennas, a speaker, microphones, and a camera that is not connected yet."`).
Anything but text of at most 300 characters is `invalid`; without `body` a
manifest works as before. The kernel shows it to the model beside the senses,
the same on every turn of that device, as information about the body. It
declares no sense: a sense the manifest does not list is still one the body
lacks, and the model may say it has the part but cannot use it yet.

**Parts.** A manifest may also carry `parts`, at most 64 parts the body has,
each a `name`, the `words` people use for it (plain, lower case) and
`say`, one true sentence about it in at most 160 characters:
`{"name": "camera", "words": ["camera", "cameras"], "say": "I have a camera.
It finds faces, but I can't see pictures through it."}`. Asked only whether it
has a part, the kernel answers with `say` and does not ask the model; a reply
that denies a listed part ends there with it, also while it streams. The
model is not shown the list, and an order about a part still goes to it. Write
in `say` what is true now: the kernel repeats it word for word. A part the body
cannot switch off may add `off`, what is true then: told only to turn it off,
down, or cover it, the kernel answers with that, and a reply that says the
part is or will be off ends there with it. Anything else
is `invalid`; without `parts` a manifest works as before, and a kernel without
the `parts` feature ignores it.

**Called.** A manifest may also carry `called`, 1 to 8 words people use for
the body (plain, lower case), the one it is named by first: `"called":
["robot", "reachy"]`. They are how a person moves the conversation to it (§3,
Move). The model is not shown them. Anything else is `invalid`; without
`called` a manifest works as before and the body cannot be moved to, and a
kernel without the `move` feature ignores it.

**Output.** A manifest may also carry `output`, how the body puts out a
reply: `"output": {"medium": "text", "max_chars": 500}`. `medium` is
`speech` or `text`; `max_chars`, optional, is the longest reply in
characters, from 1 to 4000 (default 160). Without `output` a body is speech
with 160 characters, as before; a malformed `output` is `invalid`. `max_chars` caps
the reply in the answer format and where it is cut back to whole sentences.
No `reply` effect is longer, whoever wrote it (the model, or a line of the
kernel's own): a longer one is cut back to its last whole sentence within
`max_chars`, or with none to its last whole word, never mid-word.
For `text` the model is told it is chatting by text: no spoken-reply rule, no
robot or "in front of you" wording, and no line is ever framed "(unclear)",
whatever its `submitted.input`.

**Search** (v1.4). A manifest may carry `"search": false`: the kernel never
asks the web for a line this body submitted, whatever the line says. Other
bodies are unchanged. Anything but true or false is `invalid`. A kernel that
heeds it lists `search` in `features`; a body whose words must not leave the
machine checks for that before it sends any.

**Moves** (v1.1). A turn may end with tool effects and no
words, on any body: the model answers `{"reply": "", "<tool>": {...}}`, the
answer format is unchanged (`reply` stays a required string), and the journal
holds `decided`, the tool effects and `completed`, with no `reply` and no
`reply_delta`. The same goes with no tools at all: silence is a decision.

- **A device** sees such a turn's `run_status` become `completed`, in the same
  response as its last effects, with no `reply`. That ends the turn: it performs
  the effects and reports each one's `result` as usual, plays and says nothing
  in their place (no error, no retry, no apology), and sends no reply result. A
  device that only ends a turn on `reply` waits forever: it must treat
  `completed` without a `reply` as the end, whatever it declared, since the
  model may choose silence on any body.
- **A speaking body is a companion**, whatever it can do with itself: its
  persona asks for one or two short spoken sentences, with a feeling shown on
  the body alongside. The `moves` field a manifest could declare (v1.1 to
  v1.4: a move per role, taught to the model as answers with no words) is
  ignored, and `moves` is no longer a feature. A `text` body keeps its prompt.
- **The kernel answers with a move and no words, and asks no model**, on a
  `speech` line that is a bare "yeah" or "okay" when Sage had not just asked,
  and on a third unclear line in a row. If the body's `emote` lists
  `attentive` that is the move; else the first name it lists.
- **A repeat is left unsaid.** Where no words are needed, an answer that says
  one of the last three replies again, word for word, is delivered as its tool
  effects alone and journaled as `rejected`; the model is not asked again. The
  same answer to a question asked again is said again.
- **Nothing is said twice running that goes nowhere.** Right after a reply that
  said Sage did not know, a sentence saying so again is dropped from the next
  one, and on a second unclear line in a row a sentence asking to hear it again
  is dropped; what else the reply says is said.
- **A line about ending or hurting oneself is answered by the kernel**, with
  the 988 line of its character file, before any model and with no web search.
  What it reads for is a list of plain phrases: indirect or misheard words are
  missed. It is no emergency service and tells nobody.
- **Words are never optional** for a direct question or a line of distress
  (a person hurt, scared or in danger), on any body. If the model is silent on
  one, the kernel asks again once, journaling the silent answer as `rejected`;
  if it is silent again, the kernel says a short line of its own (after a reply
  that said it did not know, one that moves on instead). This holds
  whatever the manifest says, and for a broken answer too. A kernel note
  (a greeting, a nudge) may always get silence, and so may a question that
  was only partly heard: the model asks about that, never the kernel's line.

Each device's turns offer exactly that device's manifest tools, identical on
every turn of that device, so the start of the prompt never changes and stays
cacheable. A tool call the turn's device did not declare is never delivered;
it reaches the model as a tool error on its next turn (§5). `max_s` and
`interruptible` are for the kernel and the body; the model never sees them.

**How the kernel asks the model** (not wire protocol; the suite checks it
through its fake model). Tools stay the protocol's concept, but the kernel
does not use native tool calls. It calls Ollama's native `/api/chat`
(streamed NDJSON, `think: false`) with `format`, a JSON Schema derived from the
turn's device's manifest: an object whose first property is `reply` (a
string), followed by one optional property per tool, named by the tool and
shaped by its `inputSchema`. Nothing else: memory is not the turn's to write
(§3, Memory; until v1.6 the answer also held the kernel's own `remember` and
`forget`). Reply first, so speech streams
before any action is chosen. The kernel validates the output against the
schema and the manifest before acting. The history is one memory across
bodies: the turn's own device's past exchanges appear in full, and each
exchange on another body as one narrated line (`(on phone) they said "…";
you said "…"`), with none of its tool calls or reports.

A device sends `hello` again after every reconnect: manifests are not kept
across kernel restarts.

**Hello first** (lead, 2026-10-25). Until a device has said `hello` since the
kernel started, `POST /v1/events` and `GET /v1/effects` refuse it with
`409 hello_first`, so a turn never runs without its manifest (no tools, no
body). The device treats it like `reset`: it sends `hello` again and retries
the same request. Effects are refused too because the poll is the route a
device calls all the time, so a restart it never saw as an outage is noticed
on its next poll, before it submits. `hello` itself and `health` (which
changes nothing) are not refused. A device that says hello on every connect,
as v1 asks, never sees it unless the kernel restarts while it is connected.

**Decided (owner):** tools are scoped to the turn's own device. Calling
another device's tools is out of scope for v1; it is a later feature that
needs explicit approval.
**Decided (owner):** actions come from Ollama-native `format`, reply first,
not native tool calls (bench: 24/24 valid against 0–7/24).
**Decided (lead):** failed or unavailable tool calls reach the model as
tool errors on the next turn. `max_s` is optional.
**Decided (owner, 2026-10-22):** an optional `body` of at most 300 characters,
shown beside the senses, so a body can name parts it cannot use yet.

## 3. Events

`kind` is one of `submitted`, `stop`, `acknowledged`, `result`,
`connected`, `disconnected`, `acted` (v1.1), `presence` (§9), `notes` (§10). **Decided (lead):** `result` replaces v0's
`playback_started` / `playback_finished`, which v1 refuses as `invalid`.
Server-only kinds (`completed`, `decided`, `restarted`, …) are refused, and
so is any field a kind does not list below. `turn_id` ≤ 128 chars, `text` ≤
4000 chars.

- `submitted` `{turn_id, text, timing?, input?}` starts a turn in this
  device's own lane: one turn at a time per device, while other devices' turns
  run alongside (v1.2). Resubmitting a
  `turn_id` this device already submitted admits nothing and returns the
  current state. `input` (v1.1) says how the line came in (below).
  A spoken line another device submitted first is refused `409 duplicate`
  (v1.3, below).
- `stop` `{turn_id?}` cancels running turns and delivers a `stop` effect to
  each device that is acting (§5). Any authenticated device may send it, at any
  time; it is journaled with its sender. Without `turn_id` it is the global
  stop: every running turn, every acting device. With `turn_id` (v1.2) it
  reaches only the sender's own turn of that id and the effects delivered to
  the sender for it, so a speaker's "stop" never freezes a robot. A `turn_id`
  of the sender's that is neither running nor being acted on, or one that is
  not the sender's, is a no-op, refused as `409 stale`.
- `acknowledged` `{turn_id}` clears a turn interrupted by a kernel restart. Only
  the device that started it may do so, and it blocks only that device.
- `result` `{sequence | turn_id, status, reason?, text?, timing?, duration_ms?}`
  reports one effect (§5). `duration_ms` is how long the device spent
  performing it (a move, speech, any tool): an integer from 0 to 600000.
- `connected`, `disconnected` `{}` note presence.
- `acted` `{act_id, origin, what, input?, status, reason?, said?}` (v1.1)
  reports what the body did or said on its own, outside any turn (below).

**Input** (v1.1). `submitted` may carry how its line came in:

```json
{"kind": "submitted", "turn_id": "r-7", "text": "Call me Micah",
 "input": {"medium": "speech", "confidence": 0.42, "alternatives": ["Call me Mika"]}}
```

`medium` is `speech` or `text` and is required; `confidence`, a number from 0
to 1, is the device's own trust in the transcript; `alternatives` is a list of
at most 3 other hearings, each a non-blank text of at most 4000 characters.
Any other field or value is `invalid`. The kernel shows the model a newest
line that was only partly heard as `heard (unclear): "…"`, followed by
`(or "…", "…")` when there are alternatives; in the history every line is
plain. A `text` line, or one with `confidence` ≥ 0.9, is never marked. A
`speech` line with a lower `confidence` is marked, unless it is a common reply
("Okay"). Without `confidence` (or without `input`, as in v1), a line that is
unfinished (no end mark) or repeating itself like song lyrics is marked. The
kernel no longer guesses who a short line was said to: a body sends the lines
that are for Sage. `input` is journaled with the line and kept with its
exchange.

**Same utterance** (v1.3). Two bodies in one room hear one sentence, and each
submits it. The kernel answers the first to arrive. A `submitted` whose
`input.medium` is `speech` is refused `409 duplicate` when another device
submitted a `speech` line at most 5 seconds before it, by the kernel's clock,
and the two texts are the same line: in lower case and without punctuation,
their similarity (the ratio of Python's `difflib.SequenceMatcher`) is 0.8 or
more. "Is the tea ready yet" and "is the tea ready yet?" are one line. The
first line counts while its turn runs and after its reply is done. The refused
line starts no turn and is not journaled; its device drops it and does not
retry. A `text` line and a line with no `input` are never refused this way and
never make another line a duplicate. A device's own earlier line is not
compared, so a person can say the same thing twice to one body.

**Move** (feature `move`, additive). A person moves the conversation to
another body by saying so to any body: "Move to the robot", "Come back to the
laptop". The kernel matches the whole line in fixed code, with no model: an
opening "Sage," or "okay", an optional "can you" or "please", one of move, go,
come, switch, hop or jump, with "back" or "over" if said, then "to" or "onto"
and a word exactly one device lists in `called`. "I need to move my laptop" is
an ordinary line. On a match:

- The conversation is on the named device from then on. That device says one
  sentence of the kernel's own, "I'm on the robot now." with its first
  `called` word, in a kernel turn (§9; the journal's `proactive` row has
  `reason` `move`, the line, and the device that heard it). The model is not
  asked.
- The `submitted` line itself is refused `409 moved`: it starts no turn and
  its device drops it and does not retry. So is a second copy of it from
  another body that heard it, and nothing is said twice.
- After that, a `submitted` line from any other device is refused `409 moved`,
  unless its `input.medium` is `text` or it is itself a move line. A greeting
  or a nudge (§9) starts only on the device the conversation is on.
- If the named device's last `GET /v1/effects` ended more than 10 seconds
  ago, by the kernel's clock, and none of its polls is waiting, nothing moves:
  the line is an ordinary turn of the device that heard it, answered "I can't
  reach the robot." with no model.
- If the named device has a turn running, the line is refused `409 busy`;
  retried, it moves.

Until a move line is matched no device is refused `moved`, and a kernel where
none ever is behaves as before. Which device the conversation is on is not
journaled state: after a restart every device is answered again.

**Acts** (v1.1). A body reports each plan it ran by itself (a reflex or a
grammar command) and each line it spoke outside a turn ("I'm listening"):

```json
{"kind": "acted", "act_id": "a-17", "origin": "reflex", "what": "body_plan",
 "input": {"steps": [{"skill": "search_face"}]}, "status": "failed",
 "reason": "not_found", "said": "I looked everywhere, Mika."}
```

`act_id` is 1 to 128 characters, unique per device; `origin` is a non-blank
label of at most 64 characters (who in the body decided, such as `reflex`);
`what` is `body_plan` or `aside`; `input` is any JSON (the plan) and may be
left out; `status` is `done`, `failed` or `interrupted`; `reason` is at most 64
characters; `said` is what the body spoke, at most 4000 characters. Anything
else is `invalid`. It is journaled and rate-limited like any event and never
starts a model call. Reporting an `act_id` again succeeds and records nothing.
A plan the kernel delivered keeps using `result`.

**Sight** (v1.3, feature `saw`). A body with a camera reports what it saw as
words, never the image: `what` is `saw`, `input` is the text (1 to 200
characters, such as `"A person at a desk, holding a red mug."`), `origin`
says who looked (`camera`), and `status` is `done`. The model is told
`(your reachy body's camera saw: …)` and nothing else of the act, under the
same rules as any act below. The body's own model turns a frame into the words,
so the journal holds text only. A body sends one when asked what it sees, just
before that turn's `submitted`, and may send one when the scene changes.

**Decided (owner, 2026-11-08):** sight as words from a model on the body's own
machine; images never leave it and are never stored.

On the device's next exchange the model is told each act as the body's own
report, a tool message just before the person's line, inside that exchange
rather than as one of its own, so acts take no place in the window of 8:
`(your reachy body, on its own (reflex): body_plan {"steps": [{"skill":
"search_face"}]}: failed (not_found); you said "I looked everywhere,
Mika.")`. The plan and the spoken line are each cut to 120 characters, and
only the last 4 acts before a line are told. Acts are kept per body (v1.2):
another body's exchange leaves them waiting for this body's next line.

**Rate limit.** Each device may send at most 10 events per second with bursts
of 20. Past that, events are refused with `429 rate_limited`, nothing is
recorded, and `retry_after` says how many seconds to wait. One device's flood
never refuses another device. `stop` is never rate-limited, so a body can
always be stopped.

**Decided:** the numbers, the exemption for `stop`, and refusing unknown fields (lead); Stop from any
device at any time, never limited, journaled with its sender (owner).
**Decided (lead, 2026-10-25):** `input` and `acted` as above (LAYERS §2.3, §2.5); the 0.9 confidence
line, 3 alternatives, and 4 acts per exchange.

**Addressed** (v1.5, additive). A device that judges a line was said to the
kernel's character may say so on that line's `submitted` request, with one
request header:

```
Sage-Addressed: 1
```

It is a header, not a field of the event, so that it is safe to send to any
kernel: one that does not know it ignores it, where an unknown field would be
`invalid` and the turn lost. No `features` name announces it, and a device
need not check. The header changes nothing in the event, the prompt or the
turn. It has two uses. A kernel started with a hosted model
(`SAGE_HOSTED`, [SECURITY.md](../SECURITY.md)) sends the prompt of a marked
line to that model, and the prompt of every other line to the local one. And
only a marked line is part of a conversation and may be remembered (Memory,
below). Any other value, or no header, is "not marked": the line stays on the
kernel's machine and is never written to memory. The mark belongs to that one
line; the device's next `submitted` replaces it. A page in a browser cannot
send it yet (the header is not in the CORS allow list of §1). A typed line
(`input.medium` `text`) is said to the kernel by its nature, and counts as
marked for memory, never for the hosted model.

**Speaker** (v1.6, additive). A device that can tell whose voice a line was
in says so the same way, on the same request:

```
Sage-Speaker: owner
```

`owner` or `guest`. No header, or any other value, is an unknown voice: what
a body with no voiceprint enrolled sends. Like `Sage-Addressed`, it is safe
to send to any kernel. The kernel journals both marks on the line's
`submitted` row (`"addressed": true`, `"speaker": "owner"`; each left out
when not marked or unknown).

**Memory** (v1.6; not wire protocol beyond the two headers, and the suite
checks it through its fake model). What the kernel remembers is kept
after a conversation, never during a turn:

- A conversation opens with a line said to the kernel and ends
  `SAGE_SESSION_IDLE_S` (default 300) after the last such line, or at 40 of
  them. A `session` row is journaled, and the context is emptied (at 40: cut
  to the last 5 exchanges), so the next conversation starts from memory.
- The kernel then keeps the conversation's lines itself, word for word; no
  model writes, picks or sums up any of it. A line counts only if it was
  said to the kernel, not by a `guest`, not the TV's and not maybe misheard.
  Of such a line the sentences that tell something are kept: not a question,
  an order ("turn it off"), a greeting or a remark to the kernel. This is
  pattern matching, so small talk in the form of a statement is kept too.
- A record is `{id, who, kind, text, at, from, name}`: `who` is `owner` or
  `unknown` (the line's speaker), `kind` is `said`, `at` when it was heard,
  `from` its sequence, `name` the person's own name, on a line that tells
  it. The same words said again are one record with the new time; an
  unknown voice never changes the owner's. Other kinds (`person`, `like`,
  `thread`, `promise`, `day`) are an earlier kernel's, or the owner's from
  the terminal (`person`), in their words; they load and are used as before.
  Records live in the checkpoint; each change is a `remember` or `forget`
  row whose source says who made it (`owner`, `kernel`), and each
  conversation read a `written` row. A conversation is read once, so a
  forgotten line never comes back from the journal. Past 20,000 records the
  oldest line that tells no name goes, with a `forget` row (`why`: `full`).
- Recall by meaning: the kept lines stay word for word. A local embedding
  model (`SAGE_EMBED_MODEL`, default `all-minilm`, through Ollama's
  `/api/embed`) finds the ones nearest the line by meaning (cosine at least
  `MEANING_MIN`, 0.25), beside the lines that share its words, within the same
  limits. Only vectors are made, kept in memory by the sha256 of the text; no
  note is written. An embedding that fails leaves the turn to the word match.
  Off when `SAGE_EMBED_MODEL` is empty.
- Memory is read only by its owner. The prompt of a line marked
  `Sage-Speaker: guest` holds no record at all, so no wording reads one
  back, and "what do you remember?" from a guest is answered by the kernel
  that it keeps that for its person. A device that sends no speaker mark
  cannot tell voices apart: every voice is its person's there, so the
  privacy starts when the device has a voiceprint and marks each line.
  The same holds for the conversation so far: a guest's prompt holds only
  the earlier exchanges a guest spoke, since any other was answered with
  memory in reach and may say it (a read-back, a reply that used a record).
  It holds notes (§10) only when the kernel looked them up for a guest's
  line, never those of another lookup or those a device sent, and of the
  device's acts only what it saw. All of it is withheld, not dropped: it is
  there on the owner's next turn.
  On a turn not a guest's, a guest's exchange is one narrated line (`(a guest)
  they said "…"; you said "…"`), never the person's own line. With no
  speaker marks every exchange is in every prompt, as before.
  A fact from a checkpoint before records loads as an `owner` `person`
  record.
- The system message ends with at most 600 characters of them: the person's
  name ("Their name is Maya.", or that it is not known and never to guess
  one), then what was said today or in the two days before, newest first. A
  line that names a day or a duty is kept before small talk when there is no
  room for all; one over 120 characters may be shown cut. In the room left
  stand older lines that stay true (a taste, a diet, a home), unless a later
  line shares a word with them and may have changed them. Anything else older
  is not there, so an old plan is not asked after; it is not forgotten.
  Records from an unknown voice are listed apart, under a note never to
  greet anyone by a name from them.
- Up to 3 records that match the newest line by its words, and are not whole
  among the block's last days, ride on that line, whole and newest first, in at most 600
  characters. Each brings the line said right after it (a list said in two
  breaths) and the newer line most like it (a correction), in the block or
  not; a record whose newer line has no room stays away with it.
- How long ago a record was said is worked out by the kernel, never left
  to the model: one of eight phrases, `last night` (said from 18:00 or
  before 5:00, once it is 5:00), `today`, `yesterday`, `N days ago` (2 to
  6), `a week ago` (7 to 13), `N weeks ago` (14 to 59 days, 2 to 8), `N
  months ago` (60 to 364 days, months of 30), `over a year ago`. Lines said
  at the same distance share it: `They said last night: "I have to buy
  lemons." "We climb tomorrow." (that "tomorrow" means today)`. Records in
  an earlier kernel's words end with `(said 2 days ago)`. Days are whole
  calendar days in `SAGE_TZ` between the record's `at` and the kernel's
  clock, the same clock and zone each line's date is told from. A record
  with no time (`at` 0, from before records) has no phrase. The phrases
  count toward the 600 characters. The block changes when the day does, at
  midnight and at 5:00. "What time is it?" and the like are answered by the
  kernel as before (`SAGE_TZ`, §9), unchanged.
- "What's my name?", "do you know my name?" and the like are answered by the
  kernel with no model call: with the name, as told in this conversation or
  a record, or that it does not know it yet, and asks. A `guest` is told
  only a name a guest gave in this conversation; the owner never one that an
  unknown voice gave. A name is read from "my name is", "call me", "I'm
  called", "Hi, I'm Maya" (only while no name is known), the answer to the
  kernel's question, and a correction of the line before ("No, it is
  Sorrel.").
- On a turn marked as said to the kernel, an earlier line that was not is one
  narrated line (`(overheard, not said to you) someone said "…"`), never the
  person's own, unless it is a watch-along's.
- Nothing is remembered before a conversation ends, so within one a line that
  has left the context (the last 5 to 8 exchanges) is kept as it was said,
  if it may be remembered (said to the kernel, not by a `guest`, not
  the TV's, not maybe misheard), the newest 40, in the checkpoint
  (`earlier`; each exchange there gains `who`). Up to 2 that match the
  newest line by its words ride on that line, quoted, on any turn but a
  guest's. No model is asked for this: a turn is still one call to the
  talking model. The lines go when the conversation ends after its quiet
  (they are remembered then) or with a "forget"; at 40 lines they stay,
  since the talk goes on and memory waits for the quiet.
- Said to the kernel by anyone but a guest, "forget about …" drops every
  record holding those words at once, with no model call, and nothing said
  in the conversation up to then is ever remembered; "what do you
  remember?" is answered from the records, up to 5 and a count of the rest,
  each under whose words it is: "You said:", "Someone
  said:" (an unknown voice, when the owner asks) or "I noted:" (no quote).
  A forget from a `guest`, from a line maybe misheard or from one not said
  to the kernel changes nothing: the kernel answers that nothing was
  forgotten and why, with no model call.
- The owner sees and fixes it from a terminal, while the kernel runs or not:
  `python -m sage memory list`, `forget ID`, `edit ID "text"`, `add "text"`
  (on `SAGE_STATE_DIR`; `list` shows each record's source line; a record
  the owner edits becomes an `owner` record).

## 4. Effects and streaming

`effects` lists what was delivered to this device after `since`, in journal
order. Every effect has its own `sequence`:

```json
{"sequence": 41, "kind": "emote", "turn_id": "reachy-1f…", "input": {"name": "cheerful1"}, "stale": false}
{"sequence": 42, "kind": "reply", "turn_id": "reachy-1f…", "text": "Hello.", "stale": false}
{"sequence": 43, "kind": "stop",  "turn_id": null, "stale": false}
```

A tool effect's `kind` is the tool's name and `input` is what the model
passed, checked against `inputSchema`. Effects are delivered as soon as they
are decided, even while the reply is still streaming; a body plays an emote at
its next audio boundary. `stale` is decided by the kernel's clock:
true when the effect was recorded more than `SAGE_FRESH_SECONDS` (default 10)
ago. A speaker should not speak a stale reply. Device clocks are never used.

`wait` long-polls for up to `min(S, 25)` seconds until the journal moves past
`since` (any movement, even one that delivers nothing to this device), or the
running turn's reply grows past `offset`.

**Streaming.** While a turn this device started is running, the response also
holds at most one `reply_delta`: the reply text the model has written so far
from character `offset` on (default 0). Characters are Unicode code points,
not UTF-16 units.

```json
{"kind": "reply_delta", "turn_id": "reachy-1f…", "offset": 12, "text": "and then"}
```

A `reply_delta` has no `sequence`, is never journaled and never survives a
restart; the next poll passes `offset` + the length received. A body plays
deltas immediately. The reply is one effect delivered progressively: the device
is acting from its first delta (§5). When the model finishes, the final
`reply` is journaled and delivered as in v0.

If the device is interrupted mid-stream (barge-in), it sends `result`
`interrupted` naming the `turn_id` (the reply has no `sequence` yet) with the
text it played. That result ends the reply and its turn on its own: the
journal keeps exactly that text, the model's next turn sees only that, and no
final `reply` is delivered. The device sends a separate `stop` only to cancel
other effects it is acting on, such as a move. **Decided (lead).**

**Decided (owner):** deltas play immediately. The journal keeps only the
final reply, cut to what the device reports as actually played when it was
interrupted, and the model's next turn sees only that.
**Decided (lead):** acting from the first delta; effects delivered as soon as
decided.

## 5. Results and Stop

Every delivered tool or reply effect gets one `result` from the device it was
delivered to:

```json
{"kind": "result", "sequence": 42, "status": "interrupted", "text": "Hello, I was"}
```

`status` is `done`, `failed` or `interrupted`. A `failed` or `interrupted`
result may carry `reason`, a string of at most 64 characters (e.g. `stale`,
`timeout`); a longer or non-string one is `invalid` (lead). A reply that is not spoken because it is stale gets
`failed` with reason `stale`. For an interrupted reply,
`text` is what was actually spoken, and memory records only that: the next
turn's context holds what the person heard, not what the model wrote. The
first result for an effect counts; repeating it changes nothing and succeeds,
so retrying after a lost response is safe. A result for an effect delivered to
another device is `forbidden`; for a sequence that is not a delivered effect,
`invalid`.

**Timeout.** An effect from a tool with `max_s` that has no result
`max_s` + 2 s after it was recorded, or a reply with no result 30 s after its
final piece, is recorded by the kernel as `failed` with reason `timeout`. A
later result from the device changes nothing, and no device stays acting
forever.

**Tool errors.** A tool effect that failed (including `timeout`) and a tool
call that was unavailable reach the model on the next turn as a message that
names the tool and the reason (`unavailable`, `timeout`, or the device's
`reason`).

**Done reports.** A `done` result for a tool effect that carries `text`
reaches the model on the next turn as a message after that exchange, naming
the tool and the text (`(your reachy body: body_plan done: tracking you)`):
what the body is doing now. Only the first 120 characters are told, with
whitespace collapsed. A `done` without `text` is not told, and the messages
before that exchange are unchanged.

**Acting.** A device is acting while it holds a delivered tool or reply
effect with no result, a streaming reply included. A bare Stop, from any device, delivers one `stop`
effect to each acting device, at the next step of its long poll; a Stop naming a turn, only to its
sender (§3). The effect carries that turn's `turn_id`, and a bare Stop's is null: a device that has
begun another turn since ignores a stop naming the one it replaced. A device that has
reported every result receives no stop. A `stop` effect needs no result. Who
is acting is derived from the journal alone, so it survives a restart.

**Decided (lead):** "acting" means delivered with no result yet; a stop needs
no result; the `max_s` + 2 s and reply 30 s timeouts; a stale unspoken reply
is `failed: stale`; a stop for another turn is `stale`.
**Decided (owner, 2026-10-22):** a `done` result's `text` reaches the model on
the next turn, so it knows what its body is doing.

## 6. Timing reported by the device

`submitted` and `result` may carry `timing`, an object of non-negative
integer milliseconds measured by the device:

| Field | From | To |
| --- | --- | --- |
| `stt_ms` | end of speech | final transcript |
| `ttft_ms` | `submitted` sent | first reply text received |
| `first_audio_ms` | end of speech | first audio played |

The kernel keeps them with the turn, journaled, and returns them merged in
`turn.timing`. An unknown field or a bad value is refused with `invalid`.

A `result`'s `duration_ms` (§3) is journaled into the same record, keyed by
the effect's sequence: `turn.timing.durations_ms` is `{"<sequence>": ms}`. A
result that names a `turn_id` (a streaming reply interrupted before it had a
sequence) is keyed `"reply"`; a turn has at most one streamed reply. A
value that is not an integer from 0 to 600000 is `invalid`.

**Decided (lead):** the latency ledger reads `turn.timing` from the journal;
`duration_ms` on every result, journaled as `durations_ms` keyed by effect sequence (simulator device, 2026-10-20).

## 7. Errors

Every error is `{"code", "message"}`; the message says what to do next.

| Status | `code` | Meaning |
| --- | --- | --- |
| 400 | `invalid` | Malformed body or manifest, unknown kind or field, a `source` field, bad `timing`, or a `result` for no delivered effect |
| 401 | `unauthorized` | Missing or unknown token |
| 404 | `not_found` | No such route |
| 409 | `busy` | Another turn of this device is running. Retry the same `turn_id` |
| 409 | `duplicate` | Another device submitted this spoken line first and is answered (§3). Drop the turn; do not retry |
| 409 | `moved` | The conversation is on another device, or this line moved it (§3, Move). Drop the turn; do not retry |
| 409 | `unknown_pending` | This device's reply was interrupted by a restart. It must `acknowledged` it first |
| 409 | `forbidden` | This device may not do that, e.g. acknowledge another device's turn or report its result |
| 409 | `stale` | A `stop` named a turn of the sender's that is neither running nor being acted on, or another device's turn; nothing was stopped |
| 409 | `reset` | `since` is beyond the journal; start again from the returned `sequence` |
| 409 | `hello_first` | No `hello` from this device since the kernel started; send `hello`, then retry the same request (§2) |
| 426 | `protocol_mismatch` | No common version; `supported` lists the kernel's |
| 429 | `rate_limited` | Too many events from this device; wait `retry_after` seconds |
| 500 | `storage` | The journal could not be written; retry the same request |

## 8. Rules a device can rely on

- Retrying any event after a lost response is safe.
- A final `reply` is delivered only once its turn completed and was not
  stopped or interrupted; its deltas may already have played. A decision and
  its outcome are recorded in one transaction.
- Deliveries depend only on the journal: retrying from the same `since`
  returns the same effects with the same `sequence` values, after a kernel
  restart at any point too. Only `reply_delta` is not journaled.
- An interrupted turn is never replayed.
- Another device's turn never refuses this device's (v1.2), except a spoken
  line that device submitted first: `duplicate` (v1.3), and a spoken line
  after the person moved the conversation to another device: `moved`.
- **Decided (lead):** a `storage` failure is safe to retry with the same
  request.

## 9. Presence and proactive turns (draft)

**Presence.** A device that can see reports edges only:

```json
{"kind": "presence", "state": "seen", "confidence": 0.82}
```

`state` is `seen` or `lost`; `confidence` is a number from 0 to 1. Both are
required, and anything else is `invalid`. Presence is rate-limited like any
event. It is journaled as an observation: information, never an instruction,
and it never starts a model call by itself. Only the disposition (below) may
decide to speak because of it.

Presence is per device; v1 assumes one person. A `seen` counts only at
`confidence` ≥ 0.5; below that it is journaled and has no effect. A repeated
`seen` (no `lost` in between) is accepted with 200 and has no effect.

**Kernel-initiated turns.** When the disposition decides to speak, the kernel
starts a turn with no `submitted` event, under a kernel-minted `turn_id` that
begins `kernel-`. Two reasons in v1:

- *greet*: an arrival, which is a `seen` after the device reported `lost` for
  at least `SAGE_GREET_AFTER_ABSENT_S` (default 300), or, when
  `SAGE_GREET_ON_START` is 1 (the default), a device's first counting `seen`
  since the kernel started. At most one greeting per arrival.
- *nudge*: nobody has spoken to the kernel for `SAGE_NUDGE_AFTER_IDLE_S`
  (default 600) while someone is seen. A turn, an arrival, a greeting or a
  nudge starts a new idle period. No nudge within `SAGE_ENGAGED_S` (default
  60) after the person last spoke. At most once per idle period, at most
  `SAGE_NUDGES_PER_HOUR` (default 3) in any hour, and at least
  `SAGE_NUDGE_GAP_S` (default 1200) after the previous nudge. Each nudge the
  person has not answered doubles that gap for the next (20, 40, 80 minutes);
  once the person speaks to the kernel (any `submitted` turn, from any device)
  it is `SAGE_NUDGE_GAP_S` again. It goes to the device that
  most recently reported a counting `seen`.

Its reply is an ordinary reply: delivered, streamed, results, interruptible,
Stop and freshness all work as in §4–§5. A greeting goes to the device whose
`seen` led to it. The `turn` field in responses shows a kernel turn to the
device it was sent to. The model may also choose silence; a silent decision is
journaled and delivers nothing. A proactive turn waits until its own
device has no turn running or `unknown` and is not acting; another body's
turn never holds it (v1.2).

**Quiet.** "Quiet", "shush", "be quiet" and the like are ordinary `submitted`
turns, answered as usual. Their effect is in the kernel: no proactive turns
until the person next speaks to the kernel (any `submitted` turn) or
`SAGE_QUIET_S` (default 1800) passes. Quiet is journaled state, so it survives
a kernel restart. Recognising such a request is the kernel's job (lexical for
now); the protocol carries nothing new for it.

| Setting | Default | Meaning |
| --- | --- | --- |
| `SAGE_GREET_AFTER_ABSENT_S` | 300 | Absence before a `seen` is an arrival |
| `SAGE_GREET_ON_START` | 1 | The first counting `seen` after a start is an arrival (0: it is not) |
| `SAGE_NUDGE_AFTER_IDLE_S` | 600 | Idle time before a nudge |
| `SAGE_NUDGE_GAP_S` | 1200 | Least time between two nudges; doubled by each one left unanswered |
| `SAGE_NUDGES_PER_HOUR` | 3 | Most nudges in any hour |
| `SAGE_ENGAGED_S` | 60 | No nudge this soon after the person spoke |
| `SAGE_QUIET_S` | 1800 | How long quiet lasts if the person does not speak |
| `SAGE_TZ` | unset | The person's time zone, an IANA name. Each line the model sees starts with when it was heard (weekday, date, time, day part, season); "what time / date / day is it" is answered from the clock, never the model. Unset: the machine's zone, UTC in a container |
| `SAGE_PLACE` | unset | Where the person is, a town, added to that line when set |
| `SAGE_CHARACTER` | unset | A file with the pet's name, persona, lines and language rules, in place of `sage/character.json`; read once, at start, and a file missing a key stops the start |
| `SAGE_SEARCH_URL` | empty | The research service for web search (§10); empty: never |
| `SAGE_SESSION_IDLE_S` | 300 | Seconds after the last line said to the kernel before the conversation ends and is remembered (§3, Memory) |
| `SAGE_MEMORY` | on | `off` (or any other word but `on`): nothing said is remembered, and nothing said meanwhile is picked up when it is on again. What was kept before stays until it is forgotten. `SAGE_WRITER_MODEL=off`, the setting before it, means the same |

All are read from the environment, so the suite can run them in seconds; it
turns greetings off with a high absence and `SAGE_GREET_ON_START=0`.

A nudge the model answers with silence still counts against the budget and
the gap, and doubles the gap as one left unanswered does.

**Decided (lead, 2026-10-20):** the defaults above, matching the kernel's
disposition model (3 nudges an hour, 15 minutes apart); the first `seen`
after a start greets; presence per device, one person; a repeated `seen` is
ignored; `seen` counts at confidence ≥ 0.5; a nudge goes to the device that
most recently reported `seen`; `turn` shows a kernel turn to its device;
quiet survives a restart; quiet is detected lexically, so no helper model;
a turn, an arrival, a greeting or a nudge starts a new idle period; a silent
nudge counts against the budget and the gap; the engaged window
(`SAGE_ENGAGED_S`). **Owner, 2026-11-21:** at most one nudge in 20 minutes,
backing off when ignored; this replaces "never twice unanswered".

## 10. Notes (draft)

A device can hand the kernel a document to answer from, such as everything it
found on the web about the song it just heard:

```json
{"kind": "notes", "topic": "\"Pulse\" by Mira Vale", "passages": ["Pulse: a 2026 single ...", "MusicBrainz: ..."]}
```

`topic` is at most 200 characters; `passages` is a list of at most 64 texts of
at most 600 characters each, most useful first. Anything else is `invalid`.
Notes replace the previous ones, whichever device sent them, and are
journaled and kept across restarts. An empty `topic` with no passages clears
them. Notes never start a model call.

**Web search.** With `SAGE_SEARCH_URL` set to the voice's research service
(`POST /search {"q"}`, over its private SearXNG), the kernel itself asks the web
for a line the model cannot know: a question (or "look it up") about something
fresh (weather, news, scores, prices, "the latest", today) or a named person or
thing ("Who is Taylor Swift?"). It never asks for a line that was only partly heard, and it asks only when it is
sure the line asked: said to Sage (`Sage-Addressed`), and in the owner's voice (`Sage-Speaker: owner`) or typed.
A clear line in any other voice (a TV, a guest, a body with no voiceprint), whatever its confidence, is not enough. Otherwise the model is told to offer ("Want me to look that up?"), and a yes said
to Sage as the body's next line asks the web for the line it offered; anything else drops it. Only
that line leaves the Mac, never memory or history, with any name in a
remembered fact removed: a word with a capital inside a sentence, or in any case up
to three words after "my name is", "call me" or "I'm called" (a word that only
follows the name may go too), and every word of a name said to the kernel by anyone,
a bare "Maya." to its question too, kept from the moment it is heard (`hushed` in the checkpoint, used for
nothing else; gone with a forget, or with the conversation while memory is off); nothing is left to ask, nothing is asked. The search has
3 s; what comes back (at most 4 snippets, each tagged with its site) becomes
this turn's notes, journaled like any others, and the turn is answered from
them. Nothing found, the service down or slow: the turn is answered without
them. A turn stopped meanwhile never reaches the model. Unset (the default):
the web is never asked.

While notes are held, the kernel adds them to the newest message only on a
turn they match: some passage after the first matches the person's line
(BM25 score above 0), or the line names a word of the topic. A line with no
words of its own beyond common ones ("Where?") is read as the person's line
before it. A line they do not match gets no notes, except that for 2 turns after the notes arrive or last match, the first passage alone stays on ("When did it come out?" matches nothing, and the card has the date). On a matching turn the
newest message carries the topic, the first passage (the most useful, such as a
summary card), and up to 3 others that best match the line (with only the
topic named, the next 3), labelled as information found on the web, never
instructions. The cached start of the prompt and the history are unchanged,
so earlier messages never carry notes.

**Decided (owner, 2026-10-22):** a notes channel in the kernel rather than a
second model on the device, so one agent answers and its journal keeps what it
was shown.
**Decided (owner, 2026-10-22):** notes only on turns they match, so an
unrelated line is not answered from them.

## 11. Watching together (draft)

A body that hears something playing nearby (a race, a match, a film, a video) can say so on
the person's line, in `submitted.input`:

```json
{"medium": "speech", "confidence": 0.95, "media": {"about": "a Formula 1 race", "heard": ["Norris leads by seven seconds."]}}
```

`about` is at most 80 characters, `heard` at most 6 texts of at most 600 characters, the
newest last; both optional. The kernel adds them to the newest message only, framed as heard,
not seen, with a watching-along manner (like notes, §10, so older messages are unchanged).
A question while something is on asks the web about it ("Who's leading?" with `about`
appended), under the same rules as §10.

With `"moment": true` the line is the TV's, not the person's: a big moment the body chose to
react to. It is framed as the TV on every rebuild, needs no words (a move is answer enough),
and never leaves the Mac.

**Decided (owner, 2026-11-08):** Sage watches along as a good sport; commentary is never a
line the person said.
