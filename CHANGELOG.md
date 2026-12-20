# Changelog

All notable changes to the Sage kernel and its device protocol are recorded
here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/);
the package follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
(pre-1.0: anything may change). The device protocol is versioned on its own,
as an integer (see [docs/PROTOCOL.md](docs/PROTOCOL.md#status-and-versioning)),
and every protocol change is listed under **Protocol**.

## [Unreleased]

### Fixed

- A release's `install.sh` moves an install that is there to that release; it left it on the old version. Local
  changes, or commits on no branch, stop it before it changes anything.

## [0.4.0] - 2026-12-20

### Added

- Sage on a Mac with no robot: `make install` sets it up, and it talks through the Mac's own microphone and
  speakers (`make -C devices/reachy-mini/apps/reachy_sage_voice talk`). With a robot: `make install ROBOT=<host>`.
- `install.sh`, attached to each release: it installs what is missing with Homebrew, clones the release and
  runs `make install`. An install that stops says why and where to report it.
- `make uninstall` removes Sage's jobs and containers, keeps its memory, and prints how to remove that too.
- `python3 -m evals.noise`: a written eval run K times against a model, one record of counts and metric
  values per run, and a report of each metric's mean, run-to-run spread, bootstrap 95% interval and minimum
  detectable difference. How to run and read it: [evals/README.md](evals/README.md).
- `python3 -m evals.noise run memory`: a memory benchmark of 48 scripted multi-session cases (recall in and
  across sessions, time, updates, abstention, voice), scored by code as write, read and false-memory rates
  per ability, against the kernel of any checkout (`--kernel`); `memory_off` is its no-memory control and
  `memory_gate` what a missed "said to Sage" mark costs. [evals/README.md](evals/README.md).

### Changed

- A `SAGE_DEVICES` token that is still the placeholder from `.env.example` (`replace-with...`) stops the
  kernel at start, naming the device: the placeholder is public and was accepted as a token.
- The plain speech persona fits any body: "You are Sage, a friend talking aloud with the person" (it said
  "a small robot friend talking with the person in front of you"). A body's own `body` text says what it is.
  A body that declares `moves` (the Reachy voice) keeps its own persona, unchanged.
- The voice's local text to speech times each streamed word by Pocket TTS's own attention to its
  text instead of the word's share of a guessed sentence length: a word goes out with the 80 ms
  frame it starts in (starts within 160 ms of the recogniser's for 85% of words, against 30%;
  `bench/LEDGER.md`, "Voice word timings"). A sentence that cannot be aligned keeps the guess and
  logs why once. One generation runs at a time, and the first audio waits for the second frame.
- The voice's native text to speech is deployed like the voice: its services' `pocket-on SHA=<sha>` runs it from a
  `git archive` export of one commit (`.deploy/tts/<sha>`), tested there first, with one shared model cache
  (`.deploy/hf`), a line in the deploy log and the last three exports kept. A deploy that fails loads the
  agent that ran before. How, and the one-time cache move:
  [docs/DEPLOYING.md](docs/DEPLOYING.md#voice-services-the-native-tts).

### Fixed

- **Protocol:** the `stop` effect delivered for a Stop naming a turn carries that turn's `turn_id` (a
  bare Stop's stays null). The Reachy voice body ignores a stop naming a turn it has since replaced:
  the kernel's answer to the body's own stop of a short line no longer ends the question that followed.
- The Reachy voice's status shows the motion link up again in a session after one that lost it,
  and the motion runner logs one line at each yield: how far a listening reflex went and what was left
  on the robot. These three ran on the live robot and were missing from `main`.

### Protocol

- v1.3, same utterance (§3, §7): when two devices submit the same spoken line (`input.medium: speech`)
  within 5 seconds, the kernel answers the first and refuses the second with the new error
  `409 duplicate`. The texts are compared in lower case without punctuation, by `difflib.SequenceMatcher`
  ratio at 0.8 or more. A typed line, a line with no `input` and a device's own repeat are unaffected.
  Still protocol `1`; a lone device sees no change, and a body built on `sage_device` needs none (its
  `Session.start` already returns "refused"). Before, two bodies in one room each answered the sentence.
  The checkpoint's turns gain `said` and `said_at`; earlier checkpoints read as before.

## [0.3.0] - 2026-11-23

### Added

- The pet's character is a file: its name and the near-misses of it, the persona, the examples, the notes
  to the model and the fixed spoken lines moved from `sage/policy.py` to `sage/character.json`.
  `SAGE_CHARACTER` names another file, read once at start; one missing a key, or with a key of the wrong
  kind, stops the start and names the file and the key. No prompt change with the default file.
- The language rules are in that file too: the patterns for distress, a question, the time and date, a
  request for quiet or a repeat, a web search, a claim of a sense or of being alive, and the word lists
  (common replies, requests, backchannels, stopwords, month and day names). Each pattern is a list of
  alternatives; one that is no regular expression, or that is empty, stops the start. The default file's
  rules are the ones the code held.
- Sage never claims to be sentient: a reply that says, in the first person, that it is alive,
  conscious or has feelings is held back from streaming, retried once with a note, and then that
  sentence is replaced by "I'm not alive, and I don't have feelings like you do." (behaviour row B34).
  No prompt change.
- **Protocol** (v1.4, additive): a browser body. `SAGE_ORIGINS` lists the web origins whose
  pages may call the kernel (CORS); unset, no page is answered, and any other origin gets 403.
  `"search": false` in a manifest keeps that body's lines from the web, and the `search` feature
  says the kernel heeds it.
- The text body (`python -m sage_device.text`) and the device conformance suite
  (`make conformance-device`): a body run against this kernel, with a tool check.

- **Protocol** (v1.1, additive): `moves` in a manifest and the `moves` feature. A
  turn may end with a move and no words on any body; a direct question or a line of
  distress is never silent (retried once, then a short line of the kernel's own).

- `SAGE_DEVICES_FILE`: device tokens in a file, re-read on change without a
  restart; a removed token is refused, an added one accepted, a bad file keeps
  the old tokens and is logged. `SAGE_DEVICES` alone works as before.
- Notes: a device can hand the kernel a topic and up to 64 passages (such as a
  song looked up on the web); on each turn they match, the first and the 3 that
  best match the newest line ride on the newest message, as information. Journaled and checkpointed.
- Prompt cache warm-up: when a device says hello with a manifest the kernel has
  not seen from it (the first hello after a restart, or a changed body), the
  kernel sends Ollama one background call with that device's next prompt and
  `num_predict: 1`, so its next turn skips the ~6 s cold prefill. Never while a
  turn runs, abandoned when one starts, journals nothing (stderr says `warmed`).
- Model timing: the `decided` row keeps Ollama's own counts and durations from
  its final chunk as `model_timing` {prompt_tokens, prefill_ms, gen_tokens,
  decode_ms, load_ms}; `bench/latency.py` reports prefill and decode p50/p95.
- `sage.policy.relevant(passages, query, k)`: the BM25 retriever that picks
  which notes ride on a turn, importable on its own so a device's eval can score
  the kernel's own retrieval.
- `bench/audio_llm.py`: Gemma 4 E4B/E2B audio-in (llama.cpp) measured against
  Parakeet STT on 58 synthetic clips and 20 live ones; verdict no (worse WER
  outside clean speech, and its joint "heard + reply" JSON invents what it
  heard). Results in `bench/LEDGER.md`.

### Fixed

- The pet's name heard a little wrong ("age", "saige", "sayge", "sarge" for "Sage") as a short
  line's first or last word counts as said to Sage and reaches the model; it got a head tilt and
  no answer before. No prompt change.
- A reply is never longer than the body's `max_chars`: one the model server did not cap (it ended
  in a full stop past the cap), a claim the kernel put right, and the last-resort line for a
  question or distress are cut back to a whole sentence, or else a whole word. The last resort was
  cut mid-word before; what streams stops at the cap too.
- `make backup` names the `colima` Docker context, so a default context that has fallen back to
  another daemon is never the one asked for the journal.
- The push guard also scans commit messages for a private address, a MAC address or a home folder.
- The voice's pet scorecard counts what Sage says again (its pattern named a Pipecat function that
  1.15 renamed).
- `bench/quiet.py` fails when Sage puts words to more than 10% of the lines not said to it (a first
  value, to tune on a labelled evening); it counted them and passed at 12 of 44. A move or nothing
  to such a line is never a miss.

### Protocol

- v1.2, per-device turn lanes (§1, §3, §5, §7): each device has its own turn.
  Another body's turn no longer makes a device `busy`; a turn cut off by a
  restart is `unknown_pending` only for its own device. A bare `stop` still
  stops every body; a `stop` naming a turn reaches only the sender's own turn
  and effects (a device naming another device's turn now gets `409 stale`).
  A body's `acted` reports wait for its own next exchange (at most 4 per
  body); before, any device's next exchange took them all. A greeting or
  nudge waits only on its own device's turn and effects; before, any body's
  running or `unknown` turn held every greeting.
  Still protocol `1`; a lone device sees no change. The checkpoint gains
  `lanes` (the other devices' turns); earlier checkpoints read as one lane, and
  v1.1 kernels still read the new ones.
- New error `409 hello_first` (§2, §7): `POST /v1/events` and `GET /v1/effects`
  refuse a device that has not said hello since the kernel started, so no turn
  runs without its manifest. The device says hello again and retries, as for
  `reset`. A device that says hello on every connect only sees it after a
  restart it did not notice; before, its turns ran with no tools and no body.
- v1.1, additive (§1, §3): new event `acted` `{act_id, origin, what, input?,
  status, reason?, said?}`, a body's own plan or aside, journaled and told to the
  model inside its next exchange; `submitted.input` `{medium, confidence?,
  alternatives?}`, so a typed or confidently heard line is never "(may be
  misheard)" (the 4-word guess stays for devices that send none); `features` in
  the `hello` answer; `GET /v1/health` `{ok, protocol, features}`, with a token.
- Manifests may carry `body`, the body's own description in at most 300
  characters (§2). The model sees it beside the senses and may name parts it
  cannot use yet ("I have a camera, but I can't see through it yet"); it declares
  no sense. Manifests without it work as before.
- A `done` result's `text` for a tool effect now reaches the model on the next
  turn, after that exchange, as the body's report (§5); before, only failures did.
- New event `notes` `{topic, passages}` (§10, draft). JSON bodies may be up to
  131072 bytes (was 8192). Notes ride only on turns they match (a passage after
  the first matches the line, or the line names the topic); an unrelated line
  gets none.

## [0.2.0] - 2026-10-21

### Added

- Remembered facts, as Pollen's Reachy Mini conversation app does it: the model
  may add `remember` or `forget` to its answer; facts are journaled, kept in the
  checkpoint (up to 20, 120 characters each) and rendered at the end of the fixed
  prompt prefix, so a name outlives the history window and a restart.

### Removed

- Guards that an eval ablation on qwen3:4b-instruct showed do nothing measurable:
  the act-don't-announce retry, the assistant-speak filter and its retry, the
  hotter (0.9) retry temperature, the `SAGE_REPEAT_FALLBACK` experiment, hiding
  repeated replies from the model, and dropping or holding recently said
  sentences. The repeat retry, the sense guard, misheard framing, the reminder
  line and "never unsay" stay.

### Changed

- The prompt cache now holds across turns once the window is full: the history
  is cut from 8 back to 5 exchanges in one block instead of sliding by one
  every turn, which made Ollama re-read the whole history on every turn.

## [0.1.0] - 2026-10-21

The first public release, with device protocol v1 in Draft.

### Protocol

- Device protocol v1 (Draft): MCP-shaped tool manifests, a result per effect,
  Stop delivered to every acting device, streamed reply pieces
  (`reply_delta`), timing and `duration_ms` reported by the device, a
  per-device event rate limit, coded errors, presence and kernel-initiated
  turns (§9, draft). v0 is superseded and no longer served.
- A status and versioning section: the Draft, Stable, Deprecated and Final
  states, and how a conformance-passing kernel can claim v1.

### Added

- The kernel (`sage/`), standard library only: journal, policy, disposition,
  the HTTP device listener and the Ollama `/api/chat` adapter.
- The black-box conformance suite (`conformance/`), unit tests (`tests/`) and
  an opt-in eval against a real model (`evals/`, written fixtures; live ones
  stay local in `evals/local/`).
- Docker and Make for every task; CI running lint, the dependency check,
  a secret scan, the unit tests and the conformance suite.
- Apache-2.0 license, README, CONTRIBUTING, SECURITY, Code of Conduct
  (Contributor Covenant 3.0), issue and pull request templates.

[Unreleased]: https://github.com/1xabhay/sage-kernel/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/1xabhay/sage-kernel/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/1xabhay/sage-kernel/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/1xabhay/sage-kernel/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/1xabhay/sage-kernel/releases/tag/v0.1.0
