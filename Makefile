# make deploy pipes with pipefail, which dash does not have.
SHELL := /bin/bash
PYTHON ?= python3
GITLEAKS_IMAGE := ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
RUFF_IMAGE := ghcr.io/astral-sh/ruff:0.17.1-alpine@sha256:b527bd3e15c43b4fb9fc3c0615cd2ed4df019d100459c37b0916dee999111190
SOURCES := sage tests conformance evals bench/latency.py make pyproject.toml
# A linked worktree (a parallel lane) is not the main checkout: it tests in its own project and image,
# named after its folder, and never touches the live kernel.
LINKED := $(shell [ "$$(git rev-parse --path-format=absolute --git-dir 2>/dev/null)" = \
  "$$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" ] || echo yes)
LANE := $(if $(LINKED),$(notdir $(CURDIR)),main)
MAIN_ONLY = @[ -z "$(LINKED)" ] || { echo "make $@: the live kernel runs only from the main checkout, not lane $(LANE)." >&2; exit 1; }
# One image per commit: sage-kernel:<sha>, built from git archive of a clean HEAD. make test runs it, make deploy
# runs that same image live. A dirty tree (the commit gate, work in progress) tests sage-kernel:dev-<lane>.
SHA := $(shell git rev-parse --short=12 HEAD 2>/dev/null)
DIRTY := $(shell git status --porcelain --untracked-files=no 2>/dev/null)
TEST_TAG := $(if $(DIRTY),dev-$(LANE),$(SHA))
# Tests use their own compose project, never the live one: see compose.test.yaml.
TEST := SAGE_TAG=$(TEST_TAG) docker compose -p sage-kernel-test-$(LANE) -f compose.test.yaml
# compose run --rm removes the container and leaves the project's network, one per lane, until Docker has no
# subnet left. A test run removes its own on the way out: pass, fail or interrupt. Never a down, which would
# stop another run in this lane; a network still in use stays, and the last run out removes it.
TEST_RUN = trap 'docker network rm -f sage-kernel-test-$(LANE)_default > /dev/null' EXIT; $(TEST) run --rm
LIVE := sage-kernel-kernel-1
# The Docker command that reaches the live journal (make backup, sage-up, sage-down, restore). By default the
# colima context by name: the default context has fallen back before (2026-10-20). A machine with another
# Docker sets SAGE_DOCKER=docker, in the environment or in the checkout's .env, where launchd's jobs find it too.
SAGE_DOCKER ?= $(or $(shell sed -n 's/^SAGE_DOCKER=//p' .env 2>/dev/null),docker --context colima)
export SAGE_DOCKER
DEPLOY_LOG ?= $(HOME)/Library/Logs/reachy-sage/DEPLOYS.log
# An install without Docker (make/native.py) keeps its state in this folder, and is one because the folder is there.
STATE := $(HOME)/Library/Application Support/sage-kernel
NATIVE := $(shell [ ! -d "$(STATE)" ] || echo yes)
KERNEL_LABEL := ai.sage.kernel
DOCKER_ONLY = @[ -z "$(NATIVE)" ] || { echo "make $@: this Sage runs without Docker, and $@ is for the one in Docker. \
  Its deploy and rollback: make native-on SHA=<commit>; off: make sage-down" >&2; exit 1; }
# Every project in the monorepo.
PROJECTS := . devices/common/sage_device devices/reachy-mini devices/web-intake experiments/sage-os experiments/music-telling
.PHONY: claude-code conformance-device help hooks install deploy up up-tag down image dev-image test-image backup run smoke release test check unit \
  conformance eval prompt-lock source imports docs lint vuln secrets hygiene test-all hygiene-all conventions latency \
  prune maintain-plist maintain-on maintain-off nightly nightly-plist nightly-on nightly-off sage-up sage-down restore restore-drill uninstall native-on memory

help:
	@echo "make test        unit + conformance inside the commit's image (dirty tree: dev-<lane> image)"
	@echo "make hygiene     what CI runs: source docs lint vuln secrets test"
	@echo "make run         a throwaway kernel on a free port, temp state, fake model (never 8776, never the journal)"
	@echo "make smoke       run + the README's curl walkthrough, then stop"
	@echo "make backup      read-only snapshot of the live journal into .backups/ (mode 600, integrity-checked)"
	@echo "make restore-drill  proves the newest backup (or BACKUP=<file>) restores: a throwaway kernel opens it"
	@echo "make restore     BACKUP=<file>, after make sage-down: into the live volume; the old journal is moved aside"
	@echo "make deploy      main checkout only: image, test, backup, up that image, check mounts + hello, log it"
	@echo "                 (make up is make deploy)"
	@echo "make native-on   without Docker: the kernel of SHA (HEAD) as a launchd job; also the rollback"
	@echo "make memory      what Sage remembers; ARGS='forget 3' | 'edit 3 \"text\"' | 'add \"text\"'"
	@echo "make sage-up     the whole of Sage: VM, kernel, services, TTS, voice; back by itself after a reboot"
	@echo "make sage-down   backs up the journal, stops everything, removes nothing; stays down across a reboot"
	@echo "make uninstall   undoes make install: jobs and containers removed; memory, backups and settings kept"
	@echo "rollback         SAGE_TAG=<previous sha> make up-tag   (shas: tail \$$HOME/Library/Logs/reachy-sage/DEPLOYS.log)"
	@echo "make prune       old sage-kernel/reachy-sage-* tags, voice exports, recordings, journal backups (DRY_RUN=1)"
	@echo "make maintain-on nightly backup + prune under launchd (ai.sage.maintain); maintain-off removes it"
	@echo "make nightly-on  the speech-model tests at 04:45 under launchd (ai.sage.nightly), Sage stopped meanwhile"
	@echo "make release    check tag kernel/vX.Y.Z at HEAD = pyproject version = CHANGELOG; never pushes"
	@echo "make test-all    test in every project; hygiene-all likewise; conventions reports gaps (STRICT=1 fails)"

# Tracked git hooks: the push guard and the red/green commit gate (.githooks/).
hooks:
	git config core.hooksPath .githooks

# The image of HEAD, never of the working tree: refuses uncommitted changes. Untracked files are not in it.
image:
	@[ -z "$$(git status --porcelain --untracked-files=no)" ] \
	  || { echo "make $@: commit or stash first; an image is built only from a commit." >&2; exit 1; }
	git archive HEAD | docker build -t sage-kernel:$(SHA) -

dev-image:
	docker build -q -t sage-kernel:dev-$(LANE) .

test-image: $(if $(DIRTY),dev-image,image)

# The live journal: the volume sage-kernel_kernel-data at /data, and a kernel answering on 127.0.0.1:8776
# (hello with no token: 401, so no device session is touched).
CHECK_LIVE = @docker inspect -f '{{range .Mounts}}{{.Name}}->{{.Destination}} {{end}}' $(LIVE) \
  | grep -q 'sage-kernel_kernel-data->/data ' || { echo "make $@: $(LIVE) does not mount sage-kernel_kernel-data \
  at /data: the journal is not live. Roll back: SAGE_TAG=<previous sha> make up-tag" >&2; exit 1; }; \
  code=$$(curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8776/v1/hello); [ "$$code" = 401 ] \
  || { echo "make $@: no kernel answers hello on 127.0.0.1:8776 (HTTP $$code)" >&2; exit 1; }; \
  echo "live: $$(docker inspect -f '{{.Config.Image}}' $(LIVE)), sage-kernel_kernel-data -> /data, hello answers"

# The kernel on 127.0.0.1:8776 (the old kernel keeps 8765/8766). Needs SAGE_DEVICES in the environment or .env.
deploy:
	$(MAIN_ONLY)
	$(DOCKER_ONLY)
	@mkdir -p .deploy && set -o pipefail && $(MAKE) image test backup 2>&1 | tee .deploy/$(SHA).log
	SAGE_TAG=$(SHA) docker compose up -d --wait kernel
	$(CHECK_LIVE)
	@mkdir -p $(dir $(DEPLOY_LOG)) && n=$$(awk '/^Ran [0-9]+ tests? in/ {s += $$2} END {print s + 0}' .deploy/$(SHA).log) \
	  && echo "$$(date -u +%Y-%m-%dT%H:%M:%SZ) deploy $(SHA) kernel tests $$n pass" | tee -a $(DEPLOY_LOG)

up: deploy

# Rollback, or any image make image built before: SAGE_TAG=<sha> make up-tag. No build, no tests.
up-tag:
	$(MAIN_ONLY)
	$(DOCKER_ONLY)
	@[ -n "$(SAGE_TAG)" ] || { echo "usage: SAGE_TAG=<sha> make up-tag (images: docker images sage-kernel)" >&2; exit 1; }
	docker image inspect sage-kernel:$(SAGE_TAG) > /dev/null
	SAGE_TAG=$(SAGE_TAG) docker compose up -d --wait kernel
	$(CHECK_LIVE)
	@mkdir -p $(dir $(DEPLOY_LOG)) && echo "$$(date -u +%Y-%m-%dT%H:%M:%SZ) up-tag $(SAGE_TAG) kernel" | tee -a $(DEPLOY_LOG)

# Stops the kernel; the journal stays in its volume. The tag is not needed to stop it.
down:
	$(MAIN_ONLY)
	$(DOCKER_ONLY)
	SAGE_TAG=none docker compose down

# A consistent, read-only copy of the live journal (sqlite's serialize over a mode=ro connection, inside the
# running container, or here without Docker), mode 600, integrity-checked. Safe at any time: it never writes to
# the journal. A first install has none yet: there is nothing to back up, and make up goes on. A volume with
# no running kernel to read it is still a failure.
HAS_JOURNAL = $(if $(NATIVE),[ -f "$(JOURNAL)" ],volumes=$$($(SAGE_DOCKER) volume ls -q) \
	  || { echo "make $@: Docker does not answer" >&2; exit 1; }; echo "$$volumes" | grep -qx sage-kernel_kernel-data)
READ_JOURNAL = $(if $(NATIVE),$(PYTHON),$(SAGE_DOCKER) exec $(LIVE) python3)
JOURNAL = $(if $(NATIVE),$(STATE),/data)/kernel.sqlite3
backup:
	@$(HAS_JOURNAL) \
	  || { echo "make $@: no journal yet (a first install): nothing to back up"; exit 0; }; \
	  umask 077 && mkdir -p .backups && f=.backups/journal-$$(date -u +%Y%m%dT%H%M%SZ).sqlite3 \
	  && $(READ_JOURNAL) -c "import sqlite3, sys; sys.stdout.buffer.write(sqlite3.connect(\
	  'file:' + sys.argv[1] + '?mode=ro', uri=True).serialize())" "$(JOURNAL)" > $$f && [ -s $$f ] \
	  && [ "$$($(PYTHON) -c "import sqlite3, sys; print(sqlite3.connect(f'file:{sys.argv[1]}?immutable=1', \
	  uri=True).execute('pragma integrity_check').fetchone()[0])" $$f)" = ok ] && echo "backup: $$f" \
	  || { echo "make $@: no good copy of the live journal" >&2; rm -f $$f; exit 1; }

# Without Docker: the kernel of one commit as a launchd job (make/native.py). make install runs it; by hand it is
# the deploy and the rollback (SHA=<commit>). It refuses on an install in Docker: its memory would be left behind.
native-on:
	$(MAIN_ONLY)
	$(PYTHON) make/native.py on "$(SHA)"

# The owner's view of memory, by the kernel that runs: make memory, or ARGS='forget 3'.
memory:
	@$(if $(NATIVE),cd "$$(plutil -extract WorkingDirectory raw "$(HOME)/Library/LaunchAgents/$(KERNEL_LABEL).plist")" \
	  && SAGE_STATE_DIR="$(STATE)" .venv/bin/python,$(SAGE_DOCKER) exec $(LIVE) python) -m sage memory $(or $(ARGS),list)

# The main checkout, whichever worktree runs this: the live journal's backups and the voice's exports.
MAIN_ROOT := $(shell cd "$$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/.." 2>/dev/null && pwd)

# Keeps the newest 3 tags of each sage-kernel / reachy-sage-* image and any a container uses, the newest
# 2 voice exports and the running one, a week of recording sessions, the newest 14 journal backups
# (make/prune.py). Never a volume, never a system-wide prune, never another image. DRY_RUN=1 lists only.
prune:
	$(PYTHON) make/prune.py "$(MAIN_ROOT)"

# Nightly at 04:15 under launchd: make backup, then make prune (make/maintain.plist.in).
MAINTAIN_LABEL := ai.sage.maintain
MAINTAIN_PLIST ?= $(HOME)/Library/LaunchAgents/$(MAINTAIN_LABEL).plist
MAINTAIN_LOG ?= $(HOME)/Library/Logs/reachy-sage/maintain.log
LAUNCH_PATH ?= /opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
maintain-plist:
	mkdir -p "$$(dirname "$(MAINTAIN_PLIST)")" "$$(dirname "$(MAINTAIN_LOG)")"
	sed -e "s|@LABEL@|$(MAINTAIN_LABEL)|g" -e "s|@ROOT@|$(MAIN_ROOT)|g" -e "s|@PATH@|$(LAUNCH_PATH)|g" \
	  -e "s|@LOG@|$(MAINTAIN_LOG)|g" make/maintain.plist.in > "$(MAINTAIN_PLIST)"

maintain-on: maintain-plist
	plutil -lint -s "$(MAINTAIN_PLIST)"
	-launchctl bootout gui/$$(id -u)/$(MAINTAIN_LABEL) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) "$(MAINTAIN_PLIST)"

maintain-off:
	-launchctl bootout gui/$$(id -u)/$(MAINTAIN_LABEL) 2>/dev/null
	rm -f "$(MAINTAIN_PLIST)"

# The voice services' speech-model tests (their make test-models), which may not load beside the live pet: at
# 04:45 under launchd, once the bot's log is quiet, Sage is stopped, they run, and Sage is started again
# (make/nightly.py). One line a night in NIGHTLY_LOG; the tests' own output in NIGHTLY_OUT.
NIGHTLY_LABEL := ai.sage.nightly
NIGHTLY_PLIST ?= $(HOME)/Library/LaunchAgents/$(NIGHTLY_LABEL).plist
NIGHTLY_LOG ?= $(HOME)/Library/Logs/reachy-sage/nightly.log
NIGHTLY_OUT ?= $(HOME)/Library/Logs/reachy-sage/nightly.out
nightly:
	$(MAIN_ONLY)
	$(PYTHON) make/nightly.py "$(NIGHTLY_LOG)"

# launchd's PATH has no uv on it, so the folder of the one found here goes first.
nightly-plist:
	mkdir -p "$$(dirname "$(NIGHTLY_PLIST)")" "$$(dirname "$(NIGHTLY_OUT)")"
	uv=$$(command -v uv) || { echo "make $@: uv is not on PATH; make test-models needs it." >&2; exit 1; }; \
	sed -e "s|@LABEL@|$(NIGHTLY_LABEL)|g" -e "s|@ROOT@|$(MAIN_ROOT)|g" -e "s|@PATH@|$${uv%/*}:$(LAUNCH_PATH)|g" \
	  -e "s|@LOG@|$(NIGHTLY_OUT)|g" make/nightly.plist.in > "$(NIGHTLY_PLIST)"

nightly-on: nightly-plist
	plutil -lint -s "$(NIGHTLY_PLIST)"
	-launchctl bootout gui/$$(id -u)/$(NIGHTLY_LABEL) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) "$(NIGHTLY_PLIST)"

nightly-off:
	-launchctl bootout gui/$$(id -u)/$(NIGHTLY_LABEL) 2>/dev/null
	rm -f "$(NIGHTLY_PLIST)"

# A backup is only worth what restores from it (make/restore.py). The drill never touches the live kernel: a
# throwaway kernel opens a copy of the newest backup (or BACKUP=<file>) and answers a new line. The restore puts
# BACKUP into the live volume, the kernel stopped (make sage-down); the journal it replaces is moved aside in
# the volume, never deleted.
restore-drill:
	$(PYTHON) make/restore.py drill $(BACKUP)

restore:
	$(MAIN_ONLY)
	@[ -n "$(BACKUP)" ] || { echo "usage: make restore BACKUP=.backups/journal-<time>.sqlite3 (after make sage-down)" >&2; exit 1; }
	$(PYTHON) make/restore.py restore "$(BACKUP)"

# The whole of Sage: the VM, the kernel, the voice's services, the TTS and the voice (make/updown.py). Nothing
# is built or deployed here: it starts what the deploys left. sage-down backs up the journal, stops and removes
# nothing, and stays down across a reboot; after sage-up, a reboot brings Sage back (the ai.sage.up login job).
UP_LABEL := ai.sage.up
UP_PLIST ?= $(HOME)/Library/LaunchAgents/$(UP_LABEL).plist
UP_LOG ?= $(HOME)/Library/Logs/reachy-sage/up.log
sage-up:
	$(MAIN_ONLY)
ifdef NATIVE
	$(PYTHON) make/updown.py up
else
	@mkdir -p "$(dir $(UP_PLIST))" "$(dir $(UP_LOG))"
	@sed -e "s|@LABEL@|$(UP_LABEL)|g" -e "s|@ROOT@|$(MAIN_ROOT)|g" -e "s|@PATH@|$(LAUNCH_PATH)|g" \
	  -e "s|@LOG@|$(UP_LOG)|g" make/up.plist.in > "$(UP_PLIST)"
	plutil -lint -s "$(UP_PLIST)"
	$(PYTHON) make/updown.py up
	$(CHECK_LIVE)
endif

sage-down:
	$(MAIN_ONLY)
	$(PYTHON) make/updown.py down

# From a fresh clone to a talking robot: the checks, both settings files with one new token, then every
# deploy in order and sage-up (make/install.py). A second run keeps the settings and deploys again.
# With no ROBOT: a Mac with no robot, up to the voice's make talk.
install:
	$(MAIN_ONLY)
	@$(PYTHON) -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "make install: $(PYTHON) is older than 3.11. Install with: brew install python" >&2; exit 1; }
	$(PYTHON) make/install.py "$(ROBOT)"

# Undoes make install: a backup, then the launchd jobs and the containers removed (make/uninstall.py). Never a
# volume, a backup or a settings file: it prints where they are and how a person removes them.
uninstall:
	$(MAIN_ONLY)
	@$(PYTHON) make/uninstall.py

# A throwaway native kernel: free port, temp state, the conformance suite's fake model.
run:
	$(PYTHON) make/run.py run

smoke:
	$(PYTHON) make/run.py smoke

# Checks only; tagging and pushing stay with the owner.
release:
	$(PYTHON) make/release_check.py

# Unit tests, then the conformance suite, both in Docker on Python 3.12. `check` is the old name.
test: unit conformance

# The Claude Code hook (devices/claude-code): stdlib, so it runs on the host in a second.
claude-code:
	cd devices/claude-code && $(PYTHON) -m unittest test_say

check: test

unit: test-image
	$(TEST_RUN) conformance python -m unittest discover -s tests -v

# Device protocol v1, black-box over HTTP, in Docker on Python 3.12 (compose.test.yaml)
# (its `conformance` service runs this suite). Setting SAGE_KERNEL_CMD runs on the host instead,
# against that kernel, for fast iteration.
conformance: $(if $(SAGE_KERNEL_CMD),,test-image)
ifneq ($(and $(wildcard compose.test.yaml),$(if $(SAGE_KERNEL_CMD),,yes)),)
	$(TEST_RUN) conformance python -m unittest discover -s conformance -v
else
	$(PYTHON) -m unittest discover -s conformance -v
endif

# Opt-in: live robot conversations, replayed through the kernel against real Ollama on the host.
# SAGE_MODEL=phi4-mini make eval picks the model (default qwen3:4b-instruct).
eval: test-image
	$(TEST_RUN) -e SAGE_EVAL_MODEL_URL=http://host.docker.internal:11434 -e SAGE_MODEL conformance \
	  python -m unittest discover -s evals -v

# The exact requests the model bench sends, hashed: run a model guard only when this fails (evals/README.md).
# No model runs. After a change that should alter what the model sees: CHECK=write make prompt-lock.
prompt-lock:
	$(PYTHON) -m evals.prompt_lock $(or $(CHECK),check)

# Source-tree checks on the host (sealed containers, ignore files, hooks, no machine names, the core's
# imports); they need the checkout, so they skip inside the image.
source:
	$(PYTHON) -m unittest tests.test_deploy tests.test_boundary tests.test_maintain tests.test_nightly tests.test_moves tests.test_updown tests.test_restore tests.test_install tests.test_uninstall tests.test_bootstrap tests.test_native tests.test_incidents tests.test_cli tests.test_mac_app $(if $(wildcard tests/test_docs.py),tests.test_docs)
	$(MAKE) conformance-device

# A body against this kernel: the text body, or SAGE_DEVICE_CMD="<command>" for another (conformance/test_device.py).
conformance-device:
	$(PYTHON) -m unittest discover -s conformance -p test_device.py -v

# The core imports only the standard library and its own modules.
imports:
	$(PYTHON) -m unittest tests.test_boundary

# The docs' commands and links are real.
docs:
	$(PYTHON) make/docs.py --check

# Per-turn latency of the live kernel, read from a copy of its journal: the original is never opened.
# SINCE=30 make latency keeps the last 30 minutes. ponytail: docker cp of a live WAL database can tear if the
# kernel checkpoints mid-copy; rerun, or snapshot with sqlite3's backup API if it ever matters.
latency:
	$(DOCKER_ONLY)
	@dir=$$(mktemp -d) && trap 'rm -rf "$$dir"' EXIT \
	  && docker cp -q sage-kernel-kernel-1:/data/kernel.sqlite3 "$$dir/" \
	  && for end in -wal -shm; do docker cp -q sage-kernel-kernel-1:/data/kernel.sqlite3$$end "$$dir/" 2>/dev/null || true; done \
	  && $(PYTHON) bench/latency.py "$$dir/kernel.sqlite3" $(if $(SINCE),--since-minutes $(SINCE))

# The code is streamed in, never mounted: the Colima VM cannot see this folder.
lint:
	COPYFILE_DISABLE=1 tar -c $(SOURCES) | docker run --rm -i --network none --read-only --tmpfs /tmp $(RUFF_IMAGE) \
	  sh -c 'mkdir /tmp/src && cd /tmp/src && tar -x && ruff check --no-cache .'

# Nothing to audit while the kernel has no third-party dependencies; this fails the day one is added.
vuln:
	@grep -q '^dependencies = \[\]$$' pyproject.toml && echo "No third-party dependencies: nothing to audit." \
	  || { echo "pyproject.toml declares dependencies: lock them with hashes and audit them here." >&2; exit 1; }

# Secrets anywhere in the git history (gitleaks), offline. The history goes in as a bundle of every ref, never
# mounted, so this works in a linked worktree too (where .git is only a pointer file).
secrets:
	git bundle create --quiet - --all | docker run --rm -i --network none --read-only --tmpfs /tmp:size=256m \
	  -e HOME=/tmp --entrypoint sh $(GITLEAKS_IMAGE) -c 'cat > /tmp/all.bundle && git init -q /tmp/repo \
	  && cd /tmp/repo && git fetch -q /tmp/all.bundle "+refs/*:refs/*" && rm /tmp/all.bundle \
	  && gitleaks git --redact --no-banner .'

# What CI runs.
hygiene: source docs lint vuln secrets test claude-code

# The same target in every project; a project with no Makefile yet is skipped, loudly.
FAN_OUT = failed=; for p in $(PROJECTS); do [ -f $$p/Makefile ] \
  || { echo "warning: $$p has no Makefile yet: skipped" >&2; continue; }; \
  $(MAKE) -C $$p $(1) || failed="$$failed $$p"; done; [ -z "$$failed" ] || { echo "make $@ failed in:$$failed" >&2; exit 1; }

test-all:
	@$(call FAN_OUT,test)

hygiene-all:
	@$(call FAN_OUT,hygiene)

# ponytail: report-only while the per-project PRs are open (devices Makefile, #6 experiments, imports/vuln
# targets); flip to strict (drop the STRICT switch) once they have all merged.
conventions:
	$(PYTHON) make/conventions.py $(if $(STRICT),--strict) $(PROJECTS)
