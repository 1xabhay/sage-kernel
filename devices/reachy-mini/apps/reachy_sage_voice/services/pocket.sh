#!/bin/sh
# make pocket-on: the native Pocket TTS (azelma) as a launchd LaunchAgent, from an export pinned to one
# commit, as deploy/deploy.sh runs the voice (docs/DEPLOYING.md, "Voice services: the native TTS").
# Rollback is make pocket-on SHA=<previous>: an export that is still there is built and fetched once.
# The settings (SHA, DEPLOY_ROOT, HF_HOME, POCKET_*, ...) come from the Makefile, which exports them.
set -eu
umask 077
uid=$(id -u)
agent=gui/$uid/$POCKET_LABEL
health=http://127.0.0.1:$POCKET_PORT/health
die() { echo "make pocket-on: $*" >&2; exit 1; }

[ -z "$(git status --porcelain -- .)" ] || die "the services' tree is dirty: commit or stash it first (git status -- .)"
full=$(git rev-parse --verify -q "$SHA^{commit}") || die "$SHA is not a commit here"
sha=$(git rev-parse --short=7 "$full")
git -C "$DEPLOY_ROOT" check-ignore -q .deploy/tts || die "$DEPLOY_ROOT/.deploy/ is not git-ignored"
# The weights are never fetched twice: the Makefile names the shared cache only once it exists.
[ "$HF_HOME" = "$DEPLOY_ROOT/.deploy/hf" ] || die "no model cache at $DEPLOY_ROOT/.deploy/hf. Move the \
old one there once (docs/DEPLOYING.md, \"Voice services: the native TTS\"), or mkdir -p it to fetch afresh"

src=$(pwd)
top=$(git rev-parse --show-toplevel)
prefix=$(git rev-parse --show-prefix)
out=$DEPLOY_ROOT/.deploy/tts/$sha
if [ ! -d "$out" ]; then  # an export is never rewritten: a running TTS may be in it
	rm -rf "$out.tmp" && mkdir -p "$out.tmp"
	# What the TTS runs on and what uv sync --locked reads: no other service, no Makefile.
	git -C "$top" archive "$full:${prefix%/}" pyproject.toml uv.lock tts | tar -x -C "$out.tmp"
	[ -f "$out.tmp/tts/app.py" ] || die "git archive of $sha failed"
	mv "$out.tmp" "$out"
fi
echo "pocket-on: $sha exported to $out"
cd "$out"
if [ ! -f .built ]; then  # once per export, and only when both finished
	env -u VIRTUAL_ENV uv sync --no-default-groups --group tts --locked
	(cd tts && ../.venv/bin/python app.py fetch)
	touch .built
fi

# Every other TTS stops before the tests load the model, so it is never loaded twice.
$COLIMA stop reachy-sage-voice-tts-1
if [ -f "$src/$POCKET_PID" ]; then  # one started before launchd
	kill "$(cat "$src/$POCKET_PID")" || true
	rm "$src/$POCKET_PID"
fi
launchctl bootout "$agent" 2>/dev/null || true
while curl -sf -m 2 "$health" >/dev/null; do sleep 1; done
rc=0
tests=$(cd tts && HF_HUB_OFFLINE=1 ../.venv/bin/python -m unittest -q test_app 2>&1) || rc=$?
printf '%s\n' "$tests" | tail -n 12
[ "$rc" -eq 0 ] || die "the TTS tests fail at $sha: not started. make pocket-off brings the Docker TTS back."
passed=$(printf '%s\n' "$tests" | sed -n 's/^Ran \([0-9]*\) tests\{0,1\} in .*/\1/p' | tail -n 1)

# The template is this checkout's, so a rollback to an older commit renders too.
make -s -C "$src" pocket-plist POCKET_SERVICES="$out"
launchctl bootstrap "gui/$uid" "$POCKET_PLIST"
until curl -sf -m 2 "$health" | grep -q true; do sleep 1; done
echo "pocket-on: $sha is running ($POCKET_LABEL, log $POCKET_LOG)"

mkdir -p "$(dirname "$DEPLOY_LOG")"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) deploy $sha tts tests $passed pass" >> "$DEPLOY_LOG"

# The last three exports stay, for rollback; only .deploy/tts is touched.
cd "$DEPLOY_ROOT/.deploy/tts" && touch "$sha"
ls -1t | grep -E '^[0-9a-f]{7,40}$' | tail -n +4 | while read -r old; do
	rm -rf "./$old" && echo "pocket-on: removed the old export $old"
done
