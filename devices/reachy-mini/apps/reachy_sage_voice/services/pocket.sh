#!/bin/sh
# make pocket-on: the native Pocket TTS (azelma) as a launchd LaunchAgent, from an export pinned to one
# commit, as deploy/deploy.sh runs the voice (docs/DEPLOYING.md, "Voice services: the native TTS").
# make stt-on runs it too, for the speech to text of an install without Docker: POCKET_SERVICE=stt.
# Rollback is make pocket-on SHA=<previous>: an export that is still there is built and fetched once.
# If the tests fail or the new agent never answers, the agent that ran before is loaded again.
# The settings (SHA, DEPLOY_ROOT, HF_HOME, POCKET_*, ...) come from the Makefile, which exports them.
set -eu
umask 077
uid=$(id -u)
agent=gui/$uid/$POCKET_LABEL
health=http://127.0.0.1:$POCKET_PORT/health
svc=$POCKET_SERVICE  # tts or stt: the folder, the dependency group and the exports name
on=pocket-on
[ "$svc" = tts ] || on=$svc-on
die() { echo "make $on: $*" >&2; exit 1; }

quiet() {  # the agent unloaded and the port free, within 30 s
	n=0
	while launchctl print "$agent" >/dev/null 2>&1 || curl -sf -m 2 "$health" >/dev/null; do
		n=$((n + 1)) && [ "$n" -le 30 ] || return 1
		sleep 1
	done
}

healthy() {  # the service answering ready, within about POCKET_WAIT_S
	n=0
	until curl -sf -m 2 "$health" | grep -q true; do
		n=$((n + 1)) && [ "$n" -le "$POCKET_WAIT_S" ] || return 1
		sleep 1
	done
}

old=""  # a copy of the plist that was installed, whatever it ran: an export, or once a checkout
trap '[ -z "$old" ] || rm -f "$old"' EXIT
back() {  # <why>: the agent that ran before, loaded again, so a failed deploy leaves a voice
	launchctl bootout "$agent" 2>/dev/null || true
	[ -n "$old" ] || die "$1: nothing is started. make $on SHA=<previous> (grep $svc $DEPLOY_LOG)"
	quiet || true
	cp "$old" "$POCKET_PLIST"
	launchctl bootstrap "gui/$uid" "$POCKET_PLIST" && healthy || die "$1, and the agent that ran before did \
not come back ($POCKET_PLIST, log $POCKET_LOG): make $on SHA=<previous>"
	die "$1. The agent that ran before is running again; $sha is not deployed."
}

[ -z "$(git status --porcelain -- .)" ] \
	|| die "the services' tree is dirty: commit or stash it first (git status -- .)"
full=$(git rev-parse --verify -q "$SHA^{commit}") || die "$SHA is not a commit here"
sha=$(git rev-parse --short=7 "$full")
git -C "$DEPLOY_ROOT" check-ignore -q ".deploy/$svc" || die "$DEPLOY_ROOT/.deploy/ is not git-ignored"
# The weights are never fetched twice: the Makefile names the shared cache only once it exists.
[ "$HF_HOME" = "$DEPLOY_ROOT/.deploy/hf" ] || die "no model cache at $DEPLOY_ROOT/.deploy/hf. Move the \
old one there once (docs/DEPLOYING.md, \"Voice services: the native TTS\"), or mkdir -p it to fetch afresh"

src=$(pwd)
top=$(git rev-parse --show-toplevel)
prefix=$(git rev-parse --show-prefix)
out=$DEPLOY_ROOT/.deploy/$svc/$sha
if [ ! -d "$out" ]; then  # an export is never rewritten: a running TTS may be in it
	rm -rf "$out.tmp" && mkdir -p "$out.tmp"
	# What the service runs on and what uv sync --locked reads: no other service, no Makefile.
	git -C "$top" archive "$full:${prefix%/}" pyproject.toml uv.lock "$svc" | tar -x -C "$out.tmp"
	[ -f "$out.tmp/$svc/app.py" ] || die "git archive of $sha failed"
	mv "$out.tmp" "$out"
fi
echo "$on: $sha exported to $out"
cd "$out"
if [ ! -f .built ]; then  # once per export, and only when both finished
	env -u VIRTUAL_ENV uv sync --no-default-groups --group "$svc" --locked
	(cd "$svc" && ../.venv/bin/python app.py fetch)
	touch .built
fi

# Every other TTS stops before the tests load the model, so it is never loaded twice.
if [ -f "$POCKET_PLIST" ]; then old=$(mktemp) && cp "$POCKET_PLIST" "$old"; fi
# There may be no Docker TTS on this Mac; one that would not stop still holds the port, and quiet says so.
[ "$svc" = stt ] || $COLIMA stop reachy-sage-voice-tts-1 2>/dev/null || true  # an STT in Docker is never stopped here
if [ -f "$src/$POCKET_PID" ]; then  # one started before launchd
	kill "$(cat "$src/$POCKET_PID")" || true
	rm "$src/$POCKET_PID"
fi
launchctl bootout "$agent" 2>/dev/null || true
launchctl enable "$agent"  # make sage-down disables the job, and launchd loads no disabled one
quiet || back "another $svc still holds 127.0.0.1:$POCKET_PORT"
if [ -n "${SAGE_INSTALL:-}" ]; then  # make install: the owner's own pocket-on never sets it
	echo "$on: SAGE_INSTALL is set: the $svc tests are not run on this Mac; they ran before $sha was published"
	tested="tests skipped (SAGE_INSTALL)"
else
	rc=0
	tests=$(cd "$svc" && HF_HUB_OFFLINE=1 ../.venv/bin/python -m unittest -q test_app 2>&1) || rc=$?
	printf '%s\n' "$tests" | tail -n 12
	[ "$rc" -eq 0 ] || back "the $svc tests fail at $sha"
	tested="tests $(printf '%s\n' "$tests" | sed -n 's/^Ran \([0-9]*\) tests\{0,1\} in .*/\1/p' | tail -n 1) pass"
fi

# The template is this checkout's, so a rollback to an older commit renders too.
make -s -C "$src" pocket-plist POCKET_SERVICES="$out"
launchctl bootstrap "gui/$uid" "$POCKET_PLIST" || back "$sha did not load"
healthy || back "$sha is not healthy after ${POCKET_WAIT_S}s (log $POCKET_LOG)"
echo "$on: $sha is running ($POCKET_LABEL, log $POCKET_LOG)"

mkdir -p "$(dirname "$DEPLOY_LOG")"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) deploy $sha $svc $tested" >> "$DEPLOY_LOG"

# The last three exports stay, for rollback; only .deploy/$svc is touched.
cd "$DEPLOY_ROOT/.deploy/$svc" && touch "$sha"
ls -1t | grep -E '^[0-9a-f]{7,40}$' | tail -n +4 | while read -r export; do
	rm -rf "./$export" && echo "$on: removed the old export $export"
done
