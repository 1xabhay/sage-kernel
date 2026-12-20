# Deploying

All of this is the serial lane: from the main checkout, on `main`, a clean tree, the owner aware.
Most of the targets are still being built; each says where. What is true today is marked **Today**.

## Without Docker

`make install` on a new Mac uses no Docker: the kernel (`ai.sage.kernel`) and the speech to text
(`ai.sage.reachy-stt`) are launchd jobs, each on a `git archive` export of one commit, like the text to speech.
Song research and web search run only in Docker and are not installed; both are off by default.

```sh
make native-on SHA=<commit>      # the kernel of a commit: the deploy (HEAD if unnamed) and the rollback
make -C devices/reachy-mini/apps/reachy_sage_voice/services stt-on SHA=<commit>   # the speech to text
```

- The state is one folder, `~/Library/Application Support/sage-kernel`, mode 700: the journal, and any file that
  `SAGE_CHARACTER` or `SAGE_DEVICES_FILE` names, by its full path. The kernel's sandbox lets it read no other
  ([SECURITY.md](../SECURITY.md)). After a change to `.env`, run `make native-on`.
- That folder is what makes an install native. With it there, `make backup`, `restore`, `memory`, `sage-up`,
  `sage-down`, `prune` and `uninstall` act on it. `make deploy`, `up`, `up-tag`, `down`, `latency` and the voice
  services' `deploy`, `enroll` and `unenroll` are for Docker, and refuse.
- An install in Docker stays in Docker: `make install` finds its volume (or, with Docker not answering, its `.env`)
  and deploys as before. Nothing moves its journal, and there is no command yet that does.
- `make native-on` copies the journal first, and refuses if something else answers on 8776. If the new kernel does
  not answer it says so and names the log, `~/Library/Logs/reachy-sage/kernel.log`; it does not roll back by itself.
- `kernel.log` is emptied when it passes 5 MB, checked hourly, and the part before is kept as `kernel.log.old`.
  `stt.log` has no limit yet, like the text to speech's.

The rest of this page is for a Sage in Docker, except where it says otherwise.

## Kernel

**Today:** `make up` builds the image from the checkout and starts it on `127.0.0.1:8776`,
waiting for the health check. Deploying is: be on the commit you want, then

```sh
make up
```

Rollback today is the same from the previous good commit, with one exception: a kernel of 0.4.0 or older
cannot open a journal that a newer kernel has written to. To go back that far, stop Sage (`make sage-down`),
put back the backup taken before the upgrade (`make restore BACKUP=<file>`), then deploy the old version.
What Sage learned after that backup is lost.

- `make deploy` (coming: plan C4): an image per SHA built from `git archive`, that image tested, a journal backup,
  up without `--build`, a mounts check, kernel and robot status, the SHA logged.
- Rollback: deploy the previous SHA's image, no rebuild (coming: plan C4).

Another pet or another language: copy `sage/character.json`, change it, put it in the `kernel-data` volume, set
`SAGE_CHARACTER=/data/character.json` in `.env`, then `make up`. The file is read once, at start. It must hold
every key the default holds, and each pattern must be a regular expression; a missing or wrong one stops the
start, and `docker logs` names the file and the key. Unset, the kernel is Sage, and its prompts are byte for byte what they were.

## The whole of Sage, on and off

On the owner's Mac, where the kernel, the voice's services, the TTS and the voice were each
deployed once:

```sh
make sage-down   # backs up the journal, turns the jobs off, stops the containers and frees the model
make sage-up     # starts the VM and the containers, waits until they are healthy, then loads the jobs
```

Neither builds, deploys or removes anything. After `sage-down`, Sage stays down across a reboot;
after `sage-up`, a reboot brings it back (the `ai.sage.up` login job runs `make sage-up`).

Deploy with Sage **up**, never after `sage-down`: each deploy below stops and replaces only its own
service, and checks it against the others, which have to be running. `sage-down` also turns the
launchd jobs off (`launchctl disable`), and a job that is off does not load ("Bootstrap failed: 5").

The voice services' STT and TTS tests load the real speech models, so they never run beside the
live pet. `make nightly-on` installs the `ai.sage.nightly` job: at 04:45, once the bot's log has
been quiet for 15 minutes, it stops Sage, runs the tests and starts Sage again, whatever they did:

```sh
make -C devices/reachy-mini/apps/reachy_sage_voice/services test-models   # what the job runs
make -C devices/reachy-mini/apps/reachy_sage_voice status                 # shows the last night's line
```

If you speak while it waits, or Sage is already down, it skips the night. Each night adds one line
to `~/Library/Logs/reachy-sage/nightly.log`: `pass`, `fail <suite>` or `skipped <why>`.
`make nightly-off` removes the job.

## What an install skips

`make install` runs no test suite on the person's Mac: the commit's tests ran before it was published
(CI runs the kernel's, the voice app's and the research service's; the STT and TTS contract tests, which
load the real speech models, run in the owner's deploys and nightly, not in CI). The kernel comes up with
`make image`, `make backup` and `make up-tag` in place of `make up`, so the journal is still copied before a
running kernel is replaced (without Docker: `make native-on`, which copies it too, and `stt-on`); the services' `make deploy`, `pocket-on` and the voice's `make deploy` get
`SAGE_INSTALL=1`, which skips their tests and nothing else: the health waits, the status check and the
rollbacks stay, and each says in its output and in the deploy log that the tests were skipped. Without
`SAGE_INSTALL`, every deploy tests as before.

`make uninstall` undoes it and removes no data. With no kernel container left, a later `make install`
replaces none, so it makes no new copy and starts on the volume that was kept.

## Journal

The journal is the agent's memory: the `kernel-data` volume of the compose project `sage-kernel`.
`make down` keeps it. Never `down -v`, never remove the volume, never point a test at it.

- `make backup` writes a read-only, integrity-checked copy into the gitignored `.backups/`
  (mode 600). `make deploy` and `make sage-down` run it first, and so does the nightly
  `ai.sage.maintain` job.
- What Sage remembers is in the journal's checkpoint, and its owner reads and fixes it while it runs:
  `make memory` (then `make memory ARGS='forget ID'`, `'edit ID "text"'` or `'add "text"'`). Each record shows the line it came from; a change is journaled as the owner's.
- `make restore-drill` proves the newest backup restores, without touching the live kernel: a
  throwaway kernel opens a copy and answers a new line. The nightly job runs it after the backup.
- `make restore BACKUP=.backups/journal-<time>.sqlite3`, after `make sage-down`, puts a backup
  into the live volume. The journal it replaces is kept in the volume as
  `kernel.sqlite3.before-restore-<time>`; nothing is deleted. `make sage-up` then starts Sage on it.
- Every copy is on this Mac's disk, by the owner's choice (2026-11-17): none leaves the machine.
- The volume's name is pinned in `compose.yaml`.

## Voice (on the Mac)

The voice runs on the Mac, not on the robot; it reaches the robot at `<robot-host>`.

**Today:** by hand, in a terminal, from the main checkout:

```sh
make -C devices/reachy-mini/apps/reachy_sage_voice/services up   # STT and TTS
make -C devices/reachy-mini/apps/reachy_sage_voice run
```

`make -C devices/reachy-mini/apps/reachy_sage_voice deploy` needs a terminal on the Mac with LAN
access to the robot: it asks the robot's daemon before it loads anything, and refuses if there is
no answer. An agent's shell (Claude Code's) cannot reach the robot, so the owner runs this one. It
asks the services the new voice needs (robot, kernel, STT, TTS), not the voice it replaces: a
running voice that has lost a link does not stop its own replacement.

`make deploy` in the voice app (coming: plan C5): the tests at the SHA, a preflight, a
`git archive` export into the gitignored `.deploy/voice/<sha>`, run by a launchd LaunchAgent
(KeepAlive, 10 s throttle) with its env from the voice's config folder outside the repo; the SHA
logged. Rollback: point the agent at the previous export.

## Voice services: the native TTS

The text to speech (Kyutai Pocket) runs natively as the `ai.sage.reachy-pocket` LaunchAgent, from a
`git archive` export of one commit in the gitignored `.deploy/tts/<sha>` of the main checkout,
whichever worktree deploys. No git command in a checkout changes the running service.

```sh
make -C devices/reachy-mini/apps/reachy_sage_voice/services pocket-on             # HEAD
make -C devices/reachy-mini/apps/reachy_sage_voice/services pocket-on SHA=<sha>   # a commit; also the rollback
make -C devices/reachy-mini/apps/reachy_sage_voice/services pocket-off            # the TTS off: no voice until the next pocket-on
```

`pocket-on` refuses a dirty tree, exports the commit's `tts` folder with the services'
`pyproject.toml` and `uv.lock` (an export is never rewritten), builds its environment there once
(`uv sync --locked`), stops every other TTS, runs the TTS contract tests inside the export, and only
then loads the agent and waits for it to answer (`POCKET_WAIT_S`, 120 s). The robot has no voice
while the tests run. It turns the job on first (`launchctl enable`), so it also runs after a
`sage-down`, and then the TTS runs while the rest of Sage is down. `pocket-off` unloads the agent and
removes its plist, and starts nothing: there is no Docker TTS on the Mac any more. Each deploy adds `<UTC time> deploy <sha> tts tests <n> pass` to
`~/Library/Logs/reachy-sage/DEPLOYS.log`, and the last three exports stay.

If the tests fail or the new agent never answers, the agent that ran before is loaded again and
`pocket-on` exits non-zero saying so. Rollback by hand is `pocket-on SHA=<previous>` (`grep tts` the
deploy log): while that export is still there nothing is built or fetched, and its tests run again.

The model cache (about 870 MB) is one folder, `.deploy/hf` in the main checkout, shared by every
export, by the services' `test-models` and by the nightly job: an export holds no weights. `pocket-on`
refuses until it exists. Once, on a Mac whose cache is still inside the checkout, from the main
checkout (a rename, nothing is copied; the link keeps the old path working for the TTS that is running):

```sh
mkdir -p .deploy && mv devices/reachy-mini/apps/reachy_sage_voice/services/.local/hf .deploy/hf && ln -s "$PWD/.deploy/hf" devices/reachy-mini/apps/reachy_sage_voice/services/.local/hf
```

On a new Mac, `mkdir -p .deploy/hf` instead: the first `pocket-on` fetches the weights into it.

## Robot

The robot's firewall allows SSH and the daemon only from the Mac. Changes to it run with a 90 s
rollback timer, so a mistake cannot lock the robot out.

Coming (plan B3, D6): the tracked rules `include` a hosts file that lives only on the robot,
written by `make -C devices/reachy-mini/robot allow-this-mac` (coming: plan B3); LAN SSH only
once key-only sshd is confirmed. Never write the robot's or the Mac's address in a tracked file: `<robot-host>`,
`<mac-host>`.

## Releases

| Project | Tag | What a release is |
| --- | --- | --- |
| Kernel | `kernel/vX.Y.Z` | the tag equals `pyproject.toml`'s version, CI green at that SHA, a [CHANGELOG](../CHANGELOG.md) entry |
| Voice | `voice/vX.Y.Z` | a publish of the app to its Hugging Face Space: distribution only; the robot's voice runs from the Mac, above |

- **Today:** kernel releases were tagged `v0.1.0` and `v0.2.0` (the old scheme); the Space was
  uploaded by hand.
- `make/release_check.py` checks tag, version and CI (coming: plan C4).
- `make release` in the voice app (coming: plan C5) publishes an allow-listed file set to the
  Space after a hygiene scan, with `DRY_RUN`.

### The installer's release

What a friend installs from is a `vX.Y.Z` tag, not `kernel/vX.Y.Z`. Pushing one starts
`.github/workflows/release.yml`, which makes a **draft** release with `install.sh` attached; that copy
clones the tag, not `main`. Not yet run on a real tag. The owner, on a green `main` whose CHANGELOG has a
`## [X.Y.Z]` section (a test requires one for every such tag):

```sh
git fetch origin
git tag -a vX.Y.Z -m "Sage X.Y.Z" origin/main && git push origin vX.Y.Z
gh release view vX.Y.Z          # a draft, with the asset install.sh: read it, then publish
gh release edit vX.Y.Z --draft=false --latest
```

`v0.3.0` and older tags have no `install.sh`: use a new number. From then on the one line is
`curl -fsSL https://github.com/1xabhay/sage-kernel/releases/latest/download/install.sh | sh`, and GitHub
counts the fetches, so never try it through that link yourself:

```sh
gh api repos/1xabhay/sage-kernel/releases --jq '[.[].assets[] | select(.name == "install.sh").download_count] | add'
```
