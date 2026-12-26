# Sage

[![CI](https://github.com/1xabhay/sage-kernel/actions/workflows/ci.yml/badge.svg)](https://github.com/1xabhay/sage-kernel/actions/workflows/ci.yml) [![Installer downloads](https://img.shields.io/github/downloads/1xabhay/sage-kernel/total?label=installer%20downloads)](https://github.com/1xabhay/sage-kernel/releases)

Sage is a pet that lives on your Mac: it listens, talks back and remembers you, and nothing you say leaves the machine. **A research preview,** built by one person: free, open, and honest about what it cannot do yet (known faults below).
**English only.** It does not understand or speak any other language yet.

```sh
curl -fsSLO https://github.com/1xabhay/sage-kernel/releases/latest/download/install.sh && sh install.sh
```

No robot is needed: the Mac's own microphone and speakers are the body. With a Reachy Mini, put
`ROBOT=reachy-mini.local` before `sh`. To read [install.sh](install.sh) first, run the two halves apart. Or clone it:

```sh
git clone https://github.com/1xabhay/sage-kernel ~/sage-kernel
sh ~/sage-kernel/install.sh
```

- **Requirements:** an Apple Silicon Mac with [Homebrew](https://brew.sh) and the Xcode command line tools; the
  installer stops without them. No Docker and no virtual machine. 16 GB of memory is recommended, not checked:
  less is not yet measured. About 6 GB on disk, most of it models. No account, no cloud, no telemetry.
- **New to this, or it stopped?** [Your first day with Sage](docs/START.md): no code needed. Run it again: what is done is kept.
- **Then:** open Sage from Applications (the install builds the app on your Mac), or `sage talk`. Also `sage memory`, `sage upgrade`, `sage uninstall`. Each keeps the memory, backups and settings.
- **Help is welcome:** pick or open [an issue](https://github.com/1xabhay/sage-kernel/issues).

<details><summary><b>Assumptions and constants</b>: what Sage takes as given, and its fixed numbers</summary>

**Assumed** (if one is false, Sage may not work as described):
- An Apple Silicon Mac; 16 GB of memory recommended, not checked.
- One owner per Sage, speaking English.
- The model runs locally in Ollama (`qwen3:4b-instruct` by default). A hosted model is off unless `SAGE_HOSTED=anthropic` is set.
- Nothing leaves the Mac, except web search and song research, both off until you set them.
- Memory keeps your own words, word for word; no model writes notes about you.
- A model's behaviour is measured, never proved: every claim about it below is a dated, self-run test.

**Constants** (in the code; changing one is a reviewed change):

| What | Value | Where |
|---|---|---|
| Model context | 5,120 tokens | `sage/adapters/model.py` |
| Model call timeout | 30 s | `sage/adapters/model.py` |
| Reply length | 160 characters (a body may ask for up to 4,000) | `sage/manifest.py` |
| Memory block in the prompt | 600 characters | `sage/policy.py` `RECALL_CHARS` |
| Embedding model for recall by meaning | `all-minilm`, 46 MB, local | `SAGE_EMBED_MODEL` (empty: off) |
| How near in meaning a kept line must be to ride | 0.25 (cosine) | `sage/policy.py` `MEANING_MIN` |
| What counts as "lately" | 2 days | `sage/policy.py` `FRONT_DAYS` |
| Records kept | 20,000 | `sage/policy.py` `MAX_RECORDS` |
| A record typed by the owner | 120 characters | `sage/policy.py` `MAX_FACT` |
| Tools a body may declare | 64 | `sage/manifest.py` |

</details>

**Status:** on 2026-12-19 the install ran end to end on the author's Mac, with a robot and with none, over an
existing install in Docker, and Sage answered on both. The install without Docker is newer: it is tested on
GitHub's Macs, and nobody has talked to it yet.

- **Fully local.** Speech to text, the model and the voice run on your Mac. Web search and song research use
  the internet; both are off until you set them.
- **No wake word.** Sage is always on: you talk, and it answers.
- **Remembers in your words.** It keeps what you tell it word for word; no model writes notes about you. In a test on
  2026-12-20, told only a name, it made up nothing about the person in 20 replies (two runs of 10 simulated days), and had the name
  right 10 of 10 times. Asked in the morning for last night's shopping list, it gave the whole list with nothing
  added 4 of 5 times. Self-measured, on small tests. See it all with `sage memory`.
- **Finds what you told it by meaning (new in 0.5.3).** A small local model (all-minilm, 46 MB) finds kept lines by meaning, not
  only by shared words. Asked about older and changed facts, two models were right 75-77% of the time, against 33%
  without it (self-measured on blind test sets, 2026-12-23). It does not help it notice that two facts clash.
- **Keeps up when plans change.** Told that a time had moved, 0.5.1 gave the new one 10 of 10 times; 0.5.0 gave the old one.
- **Tells you when Claude Code is done (new in 0.5.2).** If you use Claude Code, Sage can say one short line when a
  session finishes or needs you, such as "quila: done. The tests pass.", in its own voice, on your Mac. Off until you
  add two lines to your Claude Code settings: [devices/claude-code](devices/claude-code/README.md).
- **Shows what it hears (new in 0.5.2).** Talking on the Mac opens a page with what Sage heard and said, and a level meter.
- **More honest (new in 0.5.5).** Say something that clashes with what you told it, and it says so before anything
  else. On our practice set (117 questions, default model) it did this 62% of the time, up from 33%, and made things
  up 7% of the time, down from 12%.
- **Known faults in 0.5.5**: still not always: told that a guest is vegetarian, it may still say yes to butter
  chicken. Asked for your favourite colour, it may make one up. "i'm maya" in lower case is not taken as a name;
  "My name is Maya" is.
- **Coming from 0.4.0?** Paste the install line again: your memory is kept, with anything 0.4.0 made up. How to
  remove a line: [CHANGELOG](CHANGELOG.md).

## This repository

Sage is an always-on agent: a minimal, model-independent kernel, and the bodies and tools that
plug into it over one HTTP device protocol. [Reachy Mini](https://github.com/pollen-robotics/reachy_mini)
is its first body. This repository holds all of it.

## Projects

| Project | Path | What | Tests |
| --- | --- | --- | --- |
| Kernel | `/` (`sage/`, moves to `kernel/` last) | Python 3.12, stdlib only; [below](#the-kernel) | `make check` |
| Reachy Mini | [devices/reachy-mini/](devices/reachy-mini/README.md) | the voice app, the simulator, the testbench | [TESTING](docs/TESTING.md#reachy-mini-devicesreachy-mini) |
| sage-os | [experiments/sage-os/](experiments/sage-os/README.md) | a Rust kernel, an experiment | `make -C experiments/sage-os test` |
| music-telling | [experiments/music-telling/](experiments/music-telling/README.md) | songs told as a story, standalone | its README |

## Docs

[CONTRIBUTING.md](CONTRIBUTING.md) (setup, branches, lanes, red/green, the nevers),
[TESTING](docs/TESTING.md), [RUNNING-LOCALLY](docs/RUNNING-LOCALLY.md),
[DEPLOYING](docs/DEPLOYING.md), and [the index of every doc](docs/README.md).

## The kernel

Bodies and tools are plugins on one HTTP device protocol; the kernel owns
identity, memory, the journal and authorization, and never gets a shell of its own.

- **Protocol:** [docs/PROTOCOL.md](docs/PROTOCOL.md), device protocol v1 (**draft**).
- **Conformance:** [conformance/](conformance/), a black-box HTTP suite any kernel must pass unchanged.
- **Core:** [sage/](sage/), Python 3.12 standard library only.
- **Character:** [sage/character.json](sage/character.json), the pet's name, its persona, the lines it says,
  and the word lists and patterns its language is read with. `SAGE_CHARACTER` names another file: another
  pet, or another language, is a file, not a fork.
- **Design:** [docs/BLUEPRINT.md](docs/BLUEPRINT.md), [docs/DECISIONS.md](docs/DECISIONS.md),
  [docs/ROADMAP.md](docs/ROADMAP.md). Changes: [CHANGELOG.md](CHANGELOG.md).

### Quick start

With a Reachy Mini on your network and a Mac, one command takes a fresh clone to a talking robot
(`brew install uv ollama` first). It checks the tools and the robot, writes
both settings files with one new token, and deploys every part in order:

```sh
make install ROBOT=reachy-mini.local
```

No robot? `make install` alone sets Sage up for the Mac itself, and
`sage talk` then talks with it on the Mac's microphone and
speaker (headphones for the first try).

For the kernel alone, in a sealed container, you need Docker with Compose v2, `make`, and [Ollama](https://ollama.com) on the
same machine. No GPU is needed for the tests.

```sh
ollama pull qwen3:4b-instruct              # the default live-turn model (SAGE_MODEL)
ollama pull all-minilm                     # recall by meaning (SAGE_EMBED_MODEL; empty in .env for off)
cp .env.example .env && chmod 600 .env     # then set SAGE_DEVICES, see below
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # a token for your device
make up                                    # the kernel, on 127.0.0.1:8776 only
```

`SAGE_DEVICES` is `name=token,...`: one token of at least 32 random characters
per device. Issuing a token is your consent for that device. The kernel reaches
Ollama at `SAGE_MODEL_URL` (default `http://host.docker.internal:11434`, the host
as seen from the container). `make down` stops it; its journal stays in the
`kernel-data` volume.

To add or remove a body without restarting (a restart turns a running turn
`unknown`), keep its token in a file instead: set `SAGE_DEVICES_FILE=/data/devices`
in `.env` once and `make up`; from then on write the file, and the kernel picks
it up on the next request ([docs/PROTOCOL.md](docs/PROTOCOL.md) §1). The file
lives in the `kernel-data` volume, so no mount is needed. A name in `SAGE_DEVICES`
must not be in the file too; move a token into the file to be able to remove it:

```sh
printf 'lamp=<token>\n' | docker compose exec -T kernel \
  sh -c 'umask 077 && cat > /data/devices.new && mv /data/devices.new /data/devices'
```

### A first device

A device is anything that can speak HTTP: it says hello with its manifest,
posts events and long-polls for effects. With the device's token in
`SAGE_TOKEN`:

```sh
K=http://127.0.0.1:8776; A="Authorization: Bearer $SAGE_TOKEN"; J="Content-Type: application/json"
curl -s -H "$A" -H "$J" $K/v1/hello -d '{"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}}'
# -> {"protocol": 1, "sequence": N}
curl -s -H "$A" -H "$J" $K/v1/events -d '{"kind": "submitted", "turn_id": "t1", "text": "Hello!"}'
curl -s -H "$A" "$K/v1/effects?since=N&wait=20"
# -> a reply_delta while it streams, then {"sequence": S, "kind": "reply", "text": "...", ...}
curl -s -H "$A" -H "$J" $K/v1/events -d '{"kind": "result", "sequence": S, "status": "done"}'
```

Every delivered effect gets one `result`. Tools (an `emote`, a move) are
declared in the manifest, shaped like an MCP tool list. The full contract,
including streaming, Stop, timing and errors, is in [docs/PROTOCOL.md](docs/PROTOCOL.md).

### Tests

```sh
make check         # unit tests, then the conformance suite, in Docker (Python 3.12)
make lint          # ruff, in Docker
make hygiene       # lint, vuln, secrets and check; CI runs this after the source-tree checks
```

Tests never touch the live kernel: they run in their own compose project
(`compose.test.yaml`) with throwaway state. `make eval` replays conversations
through the kernel against a real Ollama model and is opt-in.

### Writing your own kernel

The conformance suite starts any kernel as a subprocess, configures it only
through environment variables, and gives it a fake Ollama. To test yours:

```sh
SAGE_KERNEL_CMD="/path/to/your-kernel" make conformance
```

A kernel that passes the unchanged suite may claim compatibility with device
protocol v1 as described in [docs/PROTOCOL.md](docs/PROTOCOL.md#status-and-versioning).
Device authors: the rules a device can rely on are in §8; a device-side suite
is on the [roadmap](docs/ROADMAP.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) (test-first, before a PR),
[SECURITY.md](SECURITY.md) (how to report a vulnerability) and the
[Code of Conduct](CODE_OF_CONDUCT.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 The Sage kernel authors; see [NOTICE](NOTICE).
