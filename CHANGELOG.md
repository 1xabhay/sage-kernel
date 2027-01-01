# Changelog

All notable changes to the Sage kernel and its device protocol are recorded
here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/);
the package follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
(pre-1.0: anything may change). The device protocol is versioned on its own,
as an integer (see [docs/PROTOCOL.md](docs/PROTOCOL.md#status-and-versioning)),
and every protocol change is listed under **Protocol**.

## [Unreleased]

### Added

- Say "Move to the robot" or "Come back to the laptop" and the same conversation goes on from that body, which says
  "I'm on the robot now." The other body stays silent until you move back. If the body you name is not running, the
  one you spoke to says "I can't reach the robot." Tested with two bodies on one machine, not yet in a room
  (preregistered §51).

### Changed

- Sage.app never sends you to Terminal: Stop is followed by a **Start Sage** button, and when a part of Sage, Ollama or
  the model is missing, or the microphone is off, the window says so with a button that puts it right.

### Fixed

- Told plainly that someone wants to die or hurt themselves, Sage gives the 988 line itself, before any model
  and with no web search. Until now the model answered in its own words, and a fixed line that named no number was
  kept for its silence. The voice says 988 and 911 digit by digit. Indirect or misheard words are still missed.
- On Reachy, Sage no longer says it has no camera. A body may list its parts, each with one true sentence, and the
  kernel answers "Do you have a camera?" with it and corrects a reply that denies a listed part. What a part can do
  (restart, update) is not covered yet.
- Told to turn off its camera, microphone, motors or speaker, Sage no longer says it did. It cannot, on the Mac or on
  Reachy, and now says so. Not covered yet: "Stop recording me", "Lower your volume" and "Mute yourself".
- Asked "Want me to look that up?", an answer that asks back ("Okay?", "Yes?") no longer sends the words to the
  web. "Why not?" is still a yes.

### Protocol

- `parts`, an optional list in a manifest, and the feature of the same name (additive; [PROTOCOL.md](docs/PROTOCOL.md)).
- `called`, an optional list in a manifest, the feature `move` and the refusal `409 moved` (additive;
  [PROTOCOL.md](docs/PROTOCOL.md), §3 "Move"). A kernel where nobody asks for a move refuses nothing new.

## [0.5.5] - 2026-12-26

More honest, and it opens like an app. Say something that clashes with what you told it and Sage says so, kindly,
before anything else. A web search runs only when Sage is sure you asked. `make install` puts Sage.app in
~/Applications.

**Coming from 0.5.4:** `sage upgrade`; the memory is kept.

### Changed

- Sage's prompt: the memory block is the whole record; what is not in it was never told, so Sage says so and does
  not guess. A good friend is honest: a claim or a plan that clashes with what you told it is corrected kindly,
  before anything else. Practice set (117 items, 3 passes): honest 33% -> 62% on qwen3:4b-instruct, 62% -> 83% on
  gemma4:e4b; made up 12% -> 7% and 9% -> 3%; recall about the same (#137).
- A kept line that speaks of someone only as "she", "he" or "they" is shown with who the person meant: (that "she"
  means Lena). The line itself stays word for word (#143).
- A web card no longer outlives its conversation or rides on one shared word: notes go when a conversation ends
  after a quiet, and a line names the topic only when it holds half the topic's words. "Why not", "go for it" and
  "sure, why not" count as a yes to a search offer; "weather in <place>" and "did you search ..." ask the web.
- A web search runs at once only for a line said to Sage in the owner's voice or typed. A clear line in an unknown
  voice (a TV, a guest) no longer searches on its confidence alone: Sage offers, and a yes runs it. With no voiceprint
  (the Mac), a spoken ask is offered as before.

### Added

- `make install` (no robot) builds Sage.app on the Mac with `app/mac/build.sh` and puts it in `~/Applications`: open
  Sage from Applications, or type `sage talk`. It replaces only a Sage.app of its own (bundle id `ai.sage.app`), and
  a build that fails stops nothing. `make uninstall` removes only that app.
- `make prompt-lock` (`python3 -m evals.prompt_lock check`): the sha256 of every request the model bench sends,
  against a fake model, in `evals/prompts.lock`. A model guard is run only when the lock changes.

### Fixed

- Reading the kernel's state takes its lock, so a read during a write never sets the journal back (#184).

## [0.5.4] - 2026-12-24

The first install, made easier. One command, `sage`, for everything after it (`sage talk`, `sage upgrade`,
`sage memory`). The installer says how long it will take, checks the disk first, finds a Homebrew that was just
installed, and warms the model so the first reply is quick. The talk window says when it is ready, shows the
microphone fix when macOS refused it, and has a Stop button. Memory and honesty did not change.

**Coming from 0.5.3:** paste the install line again; the memory is kept. After that, `sage upgrade` does it.

### Added

- `sage`, one command: `sage talk`, `sage memory`, `sage status`, `sage start` / `stop`, `sage upgrade` (the latest
  release's installer; the memory is kept), `sage version`, `sage uninstall`. Each forwards to the make target that
  does it (bin/sage). `make install` links it into Homebrew's bin; if another program's `sage` is there or on PATH
  (SageMath), it is kept and this one is `sagek`. `make uninstall` removes only its own link.
- The Claude Code hook (`devices/claude-code/say.py`) plays on Windows with the stdlib `winsound`; the Mac keeps `afplay`.
- Sage.app (`app/mac`): a small native window and menu-bar icon for the voice, no browser. One Swift file, built
  and ad-hoc signed with the Xcode command line tools (`sh app/mac/build.sh`); not notarised.
- Talking on the Mac: Terminal and the window say "Ready. Say hello." once the microphone is read, and the window says
  "Thinking" while a reply is on its way, so the first, slow reply is not silence.
- Talking on the Mac: when the microphone gives only silence (macOS refused it), the window shows the same fix as
  Terminal: System Settings, Privacy & Security, Microphone, turn on Terminal. It goes away when sound comes.
- Talking on the Mac: a Stop button in the window ends talking as Control-C does. Only the window's own page can press
  it (a secret address on 127.0.0.1, and its Origin is checked). Closing the tab does not stop Sage; the window and
  Terminal say so.

### Changed

- `make install` says up front that it downloads about 6 GB (15 to 40 minutes on home Wi-Fi), then names each of
  its 4 steps with its size ("Step 1 of 4: the language models (2.4 GB, the longest wait)").
- `make install` ends by loading the language model into Ollama (kept 30 minutes), so the first reply after an install
  does not wait 5 to 20 s for a cold load. If Ollama is busy, the install still ends normally.
- install.sh checks free disk before any download: with less than 8 GB free it stops and says how much there is
  (Sage downloads about 6 GB). A Mac with less than 16 GB of memory gets one line of warning, and the install goes on.

### Fixed

- install.sh finds a Homebrew that was just installed and is not on PATH yet (`/opt/homebrew/bin/brew`), uses it,
  and adds its `shellenv` line to `~/.zprofile` once, so a second paste no longer says "Homebrew is missing".
- Web notes no longer stick to every turn after a search. A link's "com" or one shared word ("want") counted as a
  match and kept the card on; now links are not words, and a line is about the notes only if it names the topic or
  the matched passages hold at least half its words.
- A web search runs only when Sage is sure it was asked: the line was said to Sage, and in the owner's voice or typed
  or heard with confidence 0.9 or more. Otherwise Sage offers to look it up, and a yes runs it. An overheard line in
  an unknown voice no longer sends its words to the web.

## [0.5.3] - 2026-12-24

Sage finds what you told it by meaning, not only by the same words. Asked about older and changed facts, two models were
right 75-77% of the time, against 33% without it (self-measured on blind test sets, preregistered pass lines, 2026-12-23).
It does not help Sage notice that two facts clash, and the other known faults are the same as 0.5.2.

**Coming from 0.5.2:** paste the install line again; it downloads one more small model (46 MB). The memory is kept as it is.

### Added

- Recall by meaning: a local embedding model (`all-minilm`, 46 MB) finds what you told Sage by meaning, not only by
  shared words. The lines stay word for word; only vectors are made, no notes. On by default: `make install` pulls
  the model, and `SAGE_EMBED_MODEL=` (empty) in `.env` turns it off. If the model is missing or Ollama does not
  answer, the turn goes on with the word match. Old and changed facts: right 75-77% against 33% on two models
  (qwen3:4b-instruct, gemma4:e4b-it-qat), self-measured on blind test sets, 2026-12-23. It does not help with facts
  that clash or with summaries across topics.

## [0.5.2] - 2026-12-23

Sage can tell you when Claude Code is done, and shows what it hears. Memory and honesty did not change: no measured gain
since 0.5.1, and the same known faults.

**Coming from 0.5.1:** paste the install line again. The memory is kept as it is.

### Added

- Claude Code: one short line in Sage's voice when a session finishes or needs you ("quila: done. The tests pass."),
  through the local text to speech only. Off until you add the two hooks in
  [devices/claude-code](devices/claude-code/README.md). It never holds up or fails Claude Code.
- Talking on the Mac opens a page that shows what Sage heard and said, with a level meter.
- The first start says "Starting the microphone and speaker. The first time takes about a minute." before the long
  silent wait.
- OBS control, the owner's voice only: change scene, start or stop recording, mute an input. Off until `SAGE_OBS_URL`
  is set; it can never start a stream.
- The README says up front that Sage is a research preview, with what it assumes and its fixed numbers.

## [0.5.1] - 2026-12-21

When a plan changes, Sage gives the new one, and it no longer makes up what you like. Tested on 2026-12-21 with
`qwen3:4b-instruct`, replies read by a person, pass lines written before the runs. On six stories written without sight
of the fix, 0.5.0 and this version, 18 questions of each kind: what changed 11 and 18 right, what was never told 18 and
18, a false "right?" corrected 13 and 15, two facts put together 6 and 6. One fault was found and repaired with these
same stories, so they are no proof for others.

**Coming from 0.5.0:** paste the install line again. The memory is kept as it is.

### Fixed

- A list said in two breaths is shown to the model in the order it was said. The second half came first, and a week later
  the model often stopped there: from one recorded prompt it gave the whole list 5 of 20 times, and now 20 of 20
  (2026-12-21). Only a line that stops at a comma is joined to the next.
- "What do I like?" is answered by the kernel: with the person's own lines about what they like, or that they have not
  said yet. Told only a name, 0.5.0's model made likings up 8 of 8 times (2026-12-21). When they told one in this
  conversation, the model still answers, and it still does for "What's my favourite colour?".
- What stays true about someone ("She's vegetarian", "I work at the harbour") is in the prompt however long ago it was
  said, when the lines of the last days leave room and no later line may have changed it. 0.5.0 left out every line
  older than two days, so, asked about butter chicken for a guest who is vegetarian, it did not mention that, 5 of 5
  times. An old plan is still not brought up. A question about food also finds what someone does not eat.
- An old line that is found for a question comes with the later line most like it, that one first, or not at all. 0.5.0
  put the old line alone beside the question when the later one was already in the prompt: told a flight had changed to
  nine, it answered six, 5 of 5 times (2026-12-21).

### Known faults

- Two facts told on different days are seldom put together. Told that a guest is vegetarian, Sage still says yes to
  butter chicken, 5 of 5 times, and only then says to make it with no meat (2026-12-21).
- Say something wrong about what you told it, and it may agree: it corrected 15 of 18 (0.5.0: 13 of 18).
- "What's my favourite colour?" may still get a made-up answer.
- "i'm maya", in lower case or with no greeting before it, is not taken as a name. "My name is Maya" is.
- A statement that opens like an order is not kept.
- English only.

## [0.5.0] - 2026-12-21

Sage keeps what you said, in your words, and no longer writes its own notes about you. Tested on 2026-12-20 with
`qwen3:4b-instruct`, against pass lines written before the runs: told only a name, 0 of 20 replies in two runs of 10 simulated days made
something up about the person, and the name was right 10 of 10 times. Told a shopping list and a plan at night and
asked in the morning, it gave the whole list with nothing added 4 of 5 times (once it added a soccer jersey) and the
plan 5 of 5.

**Coming from 0.4.0:** paste the install line again. The memory is backed up first, and what Sage remembers is kept.
That includes anything 0.4.0 made up: look with `make -C ~/sage-kernel memory`, and remove a line with
`make -C ~/sage-kernel memory ARGS='forget 3'`. An install in Docker stays in Docker. 0.4.0 cannot open the memory
once 0.5.0 has used it: going back needs the backup (docs/DEPLOYING.md).

**Known faults:**

- Corrected on 2026-12-21, after the release: Sage does still make things up about the person in its replies. Told only a
  name, then asked "What do I like?", it named things nobody had told it 8 of 8 times. The 20 replies above did not ask
  that. What it keeps in memory stays word for word.
- A line you correct stays beside its correction, so Sage may still use the old one: told that a time had changed, it
  gave the old time 5 of 5 times (2026-12-21). Say "Forget about ..." to remove it.
- Say something wrong about what you told it ("She loves chicken, right?") and it may agree: 5 of 5 times.
- "i'm maya", in lower case or with no greeting before it, is not taken as a name. "My name is Maya" is.
- A statement that opens like an order is not kept.
- The model can still make up other small things: once it said that snow was falling.
- English only.

### Changed

- A new install uses no Docker, no Colima and no virtual machine (2026-12-20). The kernel and the speech to text
  run as launchd jobs on an export of one commit, the kernel in a macOS sandbox, its state in
  `~/Library/Application Support/sage-kernel`. An install in Docker stays in Docker, and nothing moves its journal.
  `make backup`, `restore`, `sage-up`, `sage-down`, `prune` and `uninstall` work for both. New: `make native-on`
  (deploy and rollback without Docker) and `make memory` (both). Not in the new install: song research, web search
  and the voiceprint (`enroll`). What the container protected and the sandbox does not is in SECURITY.md.
- Memory is kept after the conversation, not by the model mid-turn (owner, 2026-11-21: only what
  is said to Sage; a guest for one conversation; overheard speech never). `remember` and `forget`
  are gone from the answer's schema, the prompt and the examples. A conversation ends 5 minutes
  after the last line said to Sage (`SAGE_SESSION_IDLE_S`) or at 40 such lines; its context is then
  emptied, where it used to run on for hundreds of lines.
- No model writes memory (real runs, 2026-12-20: told only a name, the model stored "likes coffee in the morning",
  which Sage had asked about; asked to pick lines, it left out "My name is Maya."). The kernel keeps the person's
  statements word for word, so nothing made up is stored: not a question, an order or a greeting. Small talk is kept
  too. No promise of Sage's and no line about the day is kept any more. Those an earlier kernel stored load and are
  used as before; any that were made up stay until the owner forgets them (`python -m sage memory list`).
- `SAGE_MEMORY=off` turns memory off: nothing said meanwhile is remembered, nor picked up when it is on again.
  `SAGE_WRITER_MODEL=off` still means the same; any other value of it is no longer used.
- The prompt starts from the name and what was said today or in the two days before, newest first, with when:
  `They said last night: "I have to buy lemons."`. A "tomorrow" said last night is told as today. Older lines are
  shown only when the newest line matches them, whole, with what was said right after and what may correct them.
- "Do you know my name?" is answered by the kernel: with the name, or that it does not know it yet, and it asks
  ("You're Alex, right?" to someone who never said, 2026-12-20). Also read as a name now: "Call me …", "I'm called …",
  "Hi, I'm Maya", and "No, it is Sorrel." after one. A name told in these ways never leaves in a web search, in
  lower case too, nor one given as a bare answer ("Maya."), nor before the conversation is over; a word close
  behind it may go from the search with it.
- A name the model stars for stress is said: "You're *Maya*." came out as "You're .".
- A line not said to Sage, such as the TV's, is told as overheard on a turn that is, and no longer as the person's own.
- "What do you remember?" speaks to the person: "You said:", "Someone said:", or "I noted:" for a record in older
  words, where it said "Their name is …".
- Character keys added: `prompt.memory_no_name`, `memory_name`, `recall_quote`, `recall_tomorrow`, `last_night`,
  `lines.name_unknown`, `remembers_said`, `remembers_other`, `remembers_note`, `templates.name_known`, `patterns.my_name`,
  `name_fixed`, `name_given`, `meets`, `asks_name`, `openers`, `tells`, `nothing_told`, `tomorrow`, `timely`, `words.akin`;
  `patterns.names`, `about_self`, `words.stopwords` and `proactive.greet` changed. A custom character file needs them.
- `facts` in the checkpoint are records `{id, who, kind, text, at, from}`. A checkpoint of an earlier
  kernel loads with every fact kept (`who` owner: only the person's own lines were remembered then;
  `kind` person). At most 20,000, was 20.
- The system prompt ends with at most 600 characters of memory, records from an unknown voice apart and
  never greeted by name from. The greeting may ask after one thing told lately, never more.
- "Forget about …" and "what do you remember?", said to Sage, are answered by the kernel with no
  model call. A forget also keeps everything said so far in that conversation from being remembered. A
  forget from a guest, an unclear line or a line not said to Sage changes nothing, and the kernel
  says that nothing was forgotten and why; the model is not asked.
- The example "I love rainy mornings." is gone from the prompt, spoken and typed: the model took it for the
  person's own liking (8 of 20 replies, v0.4.0). In its place a question, with the same answer about the rain.
- Memory is the owner's to read (owner, 2026-11-23). The prompt of a line marked `Sage-Speaker: guest`
  holds no record, in the block or on the line, and a guest's "what do you remember?" is answered by
  the kernel, not the model. A line with no speaker mark (no voiceprint enrolled) reads memory as before.
- A guest's prompt also holds none of the conversation's exchanges but those a guest spoke: the others
  were answered with memory in the prompt, so a read-back or a reply that used a record could be asked for
  again. On a turn that is not a guest's, a guest's exchange is one narrated line (`(a guest) they said …`),
  not a line of the person's own. With no speaker marks nothing changes. Exchanges in the checkpoint gain `guest`.
- A guest's prompt holds notes only when the kernel looked them up for a guest's line, and of the body's
  own acts only what it saw; the rest is there again on the owner's next turn. The checkpoint gains `notes_guest`.
- A record
  from an unknown voice that rides on the newest line sits under the never-greet-by-name note.
- A record the kernel drops for room leaves a `forget` row (`why`: `full`).
- What is said in a long conversation stays in reach after it leaves the 5 to 8 exchange window (memory
  benchmark, 2026-12: asked nine lines later, 0 of 8 answered). A line that leaves the window is kept as it
  was said, if it may be remembered (said to Sage, clearly heard, not a guest's), and up to 2 that
  match the newest line ride on that line, quoted, never on a guest's turn. No model call is added. The lines go when the conversation ends or with a forget;
  the newest 40 are kept. The checkpoint gains `earlier`, and its exchanges `who`. Character key added:
  `prompt.earlier`.
- How long ago something was said is worked out by the kernel, not the model (memory benchmark, 2026-12: time
  questions answered right 44% of the time with the memory stored 94%). Each record in the memory block and on
  the newest line ends with `(said today)`, `yesterday`, `N days ago` (2 to 6), `a week ago` (7 to 13),
  `N weeks ago` (14 to 59 days), `N months ago` (60 to 364) or `over a year ago`: whole calendar days in
  `SAGE_TZ`, so two minutes across midnight is yesterday. A record's `at` is when its line was heard.
  The block keeps its 600 characters, and changes when the day does. Character keys added:
  `calendar.ago` (seven texts), `templates.said`.
- A hosted answer that ends with no text is answered by the local model. A local stream that is cut,
  malformed or ends before its `done` chunk fails the turn as an `OSError`, never as half an answer.
- Character keys added: `prompt.memory_withheld`, `lines.remembers_guest`, `patterns.names`.
- Character keys added: `prompt.memory_none`, `memory_unplaced`, `recalled`, `recall_kinds`,
  `lines.forgot_none`, `kept_aside`, `kept_guest`,
  `kept_unclear`, `remembers_none`,
  `templates.forgot`, `remembers_more`, `patterns.forgets`, `asks_memory`, `words.forget_that`;
  `prompt.memory` and `proactive.greet` reworded. A custom character file needs the new keys.
- Sage is a companion on every speaking body (owner, 2026-11-21). The "mostly a move" persona, its
  examples and the kernel's guess at who a short line was said to are gone; the character file's
  persona asks for one or two short spoken sentences, the answer first, with a feeling alongside.
  An example's tool call is shown only to a body that can perform it. Character keys removed:
  `name_misheard`, `prompt.moving_persona`, `moving_stay`, `move_lines`, `spoken_examples`,
  `no_repeat`, `templates.repeat`, `words.addressed`, `requests`, `hanging`. Added: `prompt.text_stay`,
  `unclear_again`, `unknown_again`, `asked_last`, `lines.move_on`, `patterns.admits`, `asks_again`.
- Not knowing and not hearing are each handled once, in code: a line only partly heard is marked
  "(unclear)" on the newest message alone; a second one running adds a note not to ask again, and a
  third gets a move with no model call. After a reply that said it did not know, a note says not to
  say so again, a sentence that does is dropped, and the last resort is a line that moves on, never
  a second "don't know". After its own question, a note asks for none. The last resort for a
  question is "I'm not sure about that one.", and a garbled question never gets it.
- Context keeps only the turns Sage spoke in: a turn answered with no words, or interrupted before
  one, is not kept, and an exchange the kernel's last resort answered is not shown to the model.
- The repeat guard matches only the same words (of 373 rejections in 96 h of the live journal, 151
  were exact and 222 were the same four opening words), and asks the model nothing again: where
  silence would do, the repeat becomes its move alone; a question asked again gets its answer again.
- Nudges: at most one in 20 minutes (`SAGE_NUDGE_GAP_S` 1200, was 900), and each one left unanswered
  doubles the wait, replacing "never twice unanswered".
- `evals/companion.py` scores the conversation design on a journal's lines: as recorded, the recorded answers through this kernel
  (no model), and, with `--model`, answered again.
- The speech persona fits any body: it opens "You are Sage, a friend talking aloud with the person" (main said
  "a small robot friend talking with the person in front of you", the redesign "a small robot companion at home
  with the person talking to you"). A body's own `body` text says what it is. The rest of the persona is the
  companion's, above, for every speaking body, the Reachy voice included: it has no persona of its own any more.

### Added

- `python3 -m evals.halumem`: HaluMem, a public benchmark of memory and of what is made up, put to a throwaway
  kernel, written in the file its own evaluator reads. The dataset stays outside the repository.
  [evals/README.md](evals/README.md).
- `python3 -m evals.model_bench`: should Sage switch to another small model? 117 invented questions, scored by code, put
  to the model alone and to the whole Sage, two models compared in pairs, and a switch rule written before any model was
  run. No model has been run on it yet. [evals/README.md](evals/README.md#switch-should-sage-use-another-small-model).
- `python3 -m evals.noise compare BASE.jsonl CHANGE.jsonl`: per metric, whether a change made an eval better, worse
  or showed no difference, from two sets of records. A PR that changes talking or memory carries its output.
- `python -m sage memory list | forget ID | edit ID "text" | add "text"`: what Sage remembers, each
  record with the line it came from, for its owner to see and fix while the kernel runs.
- **Protocol** (v1.6, additive): a `submitted` request may carry `Sage-Speaker: owner` or `guest`
  beside `Sage-Addressed: 1`; both marks are journaled on the line's row. A line with no
  `Sage-Addressed` mark that was not typed is never part of a conversation or of memory.
  `sage_device` sends the speaker when told one, and the Reachy voice sends the voiceprint's verdict.
- `evals/memory.py`: `sessions <journal>` counts conversations under the rule and the share of
  lines remembered (no model).
- A hosted model for addressed turns, off by default. `SAGE_HOSTED=anthropic` with `ANTHROPIC_API_KEY`
  sends the prompt of a line its device marked as addressed to `SAGE_HOSTED_MODEL` (default
  `claude-haiku-5-5`); every other line stays on the local model. No first piece within
  `SAGE_HOSTED_DEADLINE_S` (default 2.5), or any failure before words were heard, and the local model
  answers the turn instead; the decided row's `model_timing` names the hosted `model`, or the `fallback`.
  Text only, and the key is never logged. SECURITY.md says exactly what leaves. Unset: no change.
- **Protocol** (v1.5, additive): a `submitted` request may carry the header `Sage-Addressed: 1`. A kernel
  that does not know it ignores it; no event field changes.

### Protocol

- **Changed** (v1.5): the manifest's `moves` field is ignored and `moves` is no longer listed in
  `features`; a line is framed `heard (unclear): "…"`, on the newest message only, and without a
  `confidence` only an unfinished or repeating line is; an exact repeat where no words are needed
  is delivered as its tool effects alone, with no reply; a turn with no reply is not kept in the
  model's context; `SAGE_NUDGE_GAP_S` defaults to 1200 and doubles per unanswered nudge.

### Fixed

- With no voiceprint, the TV's big moment no longer leads the person's next line, sent to the kernel as theirs.
- The Reachy voice joins an earlier piece of speech (held, cut off, or a turn with no reply yet) to the next line
  only when both carry the same speaker mark; a guest's words no longer reach the kernel as the owner's, or the reverse.
- The voice says "I heard you, but my model is not answering." when a turn the person began fails with no words,
  and logs the Ollama command to check; it used to say nothing. Not for a turn nobody began, not over
  someone speaking, and for failures in a row again only after 5 minutes.
- On a Mac, `talk` with a microphone that gives nothing ends with one line naming the Mac's microphone setting, not a
  traceback about the robot's mic. It prints the same line, and goes on, after 10 seconds of exactly zero audio.
- A release's `install.sh` moves an install that is there to that release; it left it on the old version. Local
  changes, commits on no branch, or a clone newer than the release stop it before it changes anything.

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

[Unreleased]: https://github.com/1xabhay/sage-kernel/compare/v0.5.4...HEAD
[0.5.4]: https://github.com/1xabhay/sage-kernel/compare/v0.5.3...v0.5.4
[0.5.3]: https://github.com/1xabhay/sage-kernel/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/1xabhay/sage-kernel/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/1xabhay/sage-kernel/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/1xabhay/sage-kernel/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/1xabhay/sage-kernel/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/1xabhay/sage-kernel/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/1xabhay/sage-kernel/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/1xabhay/sage-kernel/releases/tag/v0.1.0
