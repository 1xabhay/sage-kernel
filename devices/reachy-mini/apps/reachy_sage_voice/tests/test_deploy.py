"""`make deploy`, `make env` and `make release`, without deploying or uploading anything.

Every make here runs with HOME in a temp folder and the make variables scrubbed, so a default
can only land in that folder; the deploy and release checks run in throwaway git repos.
"""

import http.server
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
TEMPLATE = APP / "deploy/launchd.plist.in"
MAKE_VARIABLES = {"SHA", "LABEL", "LOGS", "ENV_FILE", "PLIST", "DRY_RUN", "HF", "SPACE", "EXPORT",
                  "RECORDINGS", "POCKET_PLIST"}
PLACEHOLDERS = {"@LABEL@", "@APP@", "@SHA@", "@LOG@", "@PATH@", "@RECORDINGS@"}
POCKET = APP / "services/pocket.plist.in"
MAIN = "reachy_sage_voice.__main__"
PREFIX = "devices/reachy-mini/apps/reachy_sage_voice"
SHARED = "devices/common/sage_device"  # bundled into the app's wheel
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
       "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]


def make(cwd: Path, home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MAKE", "MFLAGS", "SAGE_", "DEPLOY_"))
           and k not in MAKE_VARIABLES}
    env.update(HOME=str(home), HF="false")  # false: an upload that slips past DRY_RUN fails
    return subprocess.run(["make", "-s", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=60)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def in_checkout() -> bool:
    return subprocess.run(["git", "rev-parse", "--git-dir"], cwd=APP.parents[3] / SHARED,
                          capture_output=True).returncode == 0


#: repo() lists the shared package with the checkout's git; make deploy tests an export with none.
needs_checkout = pytest.mark.skipif(not in_checkout(), reason="not in a git checkout (an export)")


def repo(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    """Make a throwaway repo with the app's Makefile, deploy/ and scanner, laid out as here."""
    app = tmp_path / "repo" / PREFIX
    for name in ("Makefile", "pyproject.toml", ".env.example", "README.md", "audit-ignore.txt",
                 "tests/test_hygiene.py"):
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(APP / name, app / name)
    shutil.copytree(APP / "deploy", app / "deploy")
    shared = APP.parents[3] / SHARED
    for name in git(shared, "ls-files").split():
        (tmp_path / "repo" / SHARED / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(shared / name, tmp_path / "repo" / SHARED / name)
    for name, text in (extra or {}).items():
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_text(text)
    git(tmp_path / "repo", "init", "-q")
    git(tmp_path / "repo", "add", "-f", ".")
    git(tmp_path / "repo", "commit", "-qm", "init")
    return app


def version() -> str:
    import tomllib

    return tomllib.loads((APP / "pyproject.toml").read_text())["project"]["version"]


def path_sources() -> list[str]:
    """The folders outside the app it builds from, as deploy/sources.py lists them."""
    done = subprocess.run([sys.executable, "-I", "deploy/sources.py"], cwd=APP, check=True,
                          input=(APP / "pyproject.toml").read_text(), capture_output=True, text=True)
    return [line.split()[0] for line in done.stdout.splitlines()]


# The launchd template


def test_the_template_keeps_the_voice_alive_and_names_no_home():
    text = TEMPLATE.read_text()
    plist = plistlib.loads(text.encode())
    assert plist["KeepAlive"] is True and plist["RunAtLoad"] is True
    assert plist["ThrottleInterval"] == 10
    assert set(re.findall(r"@[A-Z]+@", text)) == PLACEHOLDERS
    assert "/Users/" not in text and "/home/" not in text and "~" not in text


def test_the_template_runs_the_exports_own_venv_with_no_settings():
    plist = plistlib.loads(TEMPLATE.read_bytes())
    shell, flag, command = plist["ProgramArguments"]
    assert (shell, flag) == ("/bin/sh", "-c")
    # The Mac stays awake while the voice runs, and the voice stays the pid launchd watches.
    # Recordings only when the deploy names a folder: each start gets its own session in it.
    assert command == ('r="@RECORDINGS@"; [ -z "$r" ] || '
                       'export SAGE_VOICE_RECORD_DIR="$r/session-$(date +%Y%m%d-%H%M%S)"; '
                       '/usr/bin/caffeinate -i -s -w $$ & '
                       'exec "@APP@/.venv/bin/python" -u -m reachy_sage_voice')
    assert plist["WorkingDirectory"] == "@APP@"
    assert plist["StandardOutPath"] == plist["StandardErrorPath"] == "@LOG@"
    # Settings only from the .env: the plist carries PATH and the build (pet.py), so never a token.
    assert plist["EnvironmentVariables"] == {"PATH": "@PATH@", "SAGE_VOICE_BUILD": "@SHA@"}


def test_rendering_substitutes_every_placeholder(tmp_path):
    out = tmp_path / "out.plist"
    done = make(APP, tmp_path, "plist", "EXPORT=/x/voice/abc1234/app", "SHORT=abc1234",
                f"PLIST={out}")
    assert done.returncode == 0, done.stderr
    text = out.read_text()
    assert re.findall(r"@[A-Z]+@", text) == []
    plist = plistlib.loads(text.encode())
    assert plist["Label"] == "ai.sage.reachy-voice"
    assert plist["WorkingDirectory"] == "/x/voice/abc1234/app"
    assert plist["StandardOutPath"] == f"{tmp_path}/Library/Logs/reachy-sage/bot-abc1234.log"
    assert plist["ProgramArguments"][2].startswith('r=""; ')  # no recordings unless asked
    if shutil.which("plutil"):
        assert subprocess.run(["plutil", "-lint", "-s", str(out)]).returncode == 0


def test_a_deploy_that_names_a_recordings_folder_records_each_session_there(tmp_path):
    out = tmp_path / "out.plist"
    done = make(APP, tmp_path, "plist", "EXPORT=/x/app", "SHORT=abc1234", f"PLIST={out}",
                "RECORDINGS=/r/recordings")
    assert done.returncode == 0, done.stderr
    command = plistlib.loads(out.read_bytes())["ProgramArguments"][2]
    started = subprocess.run(["/bin/sh", "-c", command.split("; /usr/bin/caffeinate")[0]
                              + '; echo "$SAGE_VOICE_RECORD_DIR"'],
                             capture_output=True, text=True, check=True).stdout
    assert re.fullmatch(r"/r/recordings/session-\d{8}-\d{6}\n", started)


# The native Pocket TTS (azelma) LaunchAgent: make -C services pocket-on / pocket-off


def test_the_pocket_template_keeps_azelma_alive_offline_and_names_no_home():
    text = POCKET.read_text()
    plist = plistlib.loads(text.encode())
    assert plist["KeepAlive"] is True and plist["RunAtLoad"] is True
    assert plist["ThrottleInterval"] == 10
    assert plist["ProgramArguments"] == ["@SERVICES@/.venv/bin/python", "app.py"]
    assert plist["WorkingDirectory"] == "@SERVICES@/tts"
    # The model cache is one folder for every export, so it is never inside @SERVICES@.
    assert plist["EnvironmentVariables"] == {"HF_HUB_OFFLINE": "1", "HF_HOME": "@HF@",
                                             "PORT": "@PORT@"}
    assert plist["StandardOutPath"] == plist["StandardErrorPath"] == "@LOG@"
    assert "/Users/" not in text and "/home/" not in text and "~" not in text


def test_the_pocket_agent_renders_for_this_checkout(tmp_path):
    out = tmp_path / "pocket.plist"
    done = make(APP / "services", tmp_path, "pocket-plist", f"POCKET_PLIST={out}")
    assert done.returncode == 0, done.stderr
    text = out.read_text()
    assert re.findall(r"@[A-Z]+@", text) == []
    plist = plistlib.loads(text.encode())
    assert plist["Label"] == "ai.sage.reachy-pocket"
    assert plist["WorkingDirectory"] == f"{APP}/services/tts"
    assert plist["EnvironmentVariables"]["PORT"] == "8782"
    assert plist["StandardOutPath"] == f"{tmp_path}/Library/Logs/reachy-sage/tts-pocket.log"
    if shutil.which("plutil"):
        assert subprocess.run(["plutil", "-lint", "-s", str(out)]).returncode == 0


def services_repo(tmp_path: Path) -> Path:
    """Make a throwaway repo with the services' Makefile and what the native TTS is built from."""
    services = tmp_path / "repo" / PREFIX / "services"
    (services / "tts").mkdir(parents=True)
    for name in ("Makefile", "pocket.plist.in", "pocket.sh", "pyproject.toml", "uv.lock"):
        shutil.copy(APP / "services" / name, services / name)
    (services / "tts" / "app.py").write_text("")
    (services / "stt").mkdir()
    (services / "stt" / "app.py").write_text("")
    (tmp_path / "repo" / ".gitignore").write_text(".deploy/\n.local/\n")
    git(tmp_path / "repo", "init", "-q")
    git(tmp_path / "repo", "add", ".")
    git(tmp_path / "repo", "commit", "-qm", "init")
    return services


def cache(services: Path, tmp_path: Path, *args: str) -> str:
    """HF_HOME as the services' Makefile exports it to every recipe, test-models included."""
    done = make(services, tmp_path, "-pn", "test-models", *args)
    return re.search(r"(?m)^HF_HOME := (.*)$", done.stdout)[1]


def test_the_model_cache_is_one_folder_outside_every_checkout_and_export(tmp_path):
    # 870 MB of weights: one copy under the main checkout's .deploy, whichever worktree or export
    # runs, so test-models (by hand and nightly) and the agent read the same files.
    services = services_repo(tmp_path)
    shared = tmp_path / "repo" / ".deploy" / "hf"
    shared.mkdir(parents=True)
    assert cache(services, tmp_path) == str(shared)
    out = tmp_path / "pocket.plist"
    assert make(services, tmp_path, "pocket-plist", f"POCKET_PLIST={out}").returncode == 0
    assert plistlib.loads(out.read_bytes())["EnvironmentVariables"]["HF_HOME"] == str(shared)
    git(tmp_path / "repo", "worktree", "add", "-q", str(tmp_path / "other"))
    assert cache(tmp_path / "other" / PREFIX / "services", tmp_path) == str(shared)


def test_until_the_shared_cache_exists_the_checkouts_own_is_used(tmp_path):
    # Before the one-time move, and in a copy with no git (the Space): nothing is fetched again.
    services = services_repo(tmp_path)
    assert cache(services, tmp_path) == f"{services}/.local/hf"
    shutil.copytree(services, tmp_path / "copy")
    assert cache(tmp_path / "copy", tmp_path) == f"{tmp_path}/copy/.local/hf"


FAKE = """#!/bin/sh
# Every tool pocket-on runs, as one script: it logs its name, its arguments, where it ran and the
# model cache it was given, and keeps launchd's state in a file: the plist that is loaded. The TTS
# answers on its port while the Docker TTS is started, or an agent is loaded: but never from an
# export named in `unhealthy`. A job that make sage-down turned off (`disabled`) does not load.
here="@TOOLS@"
name="$(basename "$0")"
echo "$name $* | $PWD | ${HF_HOME:-}" >> "$here/ran"
case "$name $*" in
  uv\\ sync*) mkdir -p .venv/bin && cp "$0" .venv/bin/python ;;
  launchctl\\ enable*) rm -f "$here/disabled" ;;
  launchctl\\ bootstrap*) [ ! -f "$here/disabled" ] || { echo "Bootstrap failed: 5" >&2; exit 5; }
    cp "$3" "$here/loaded" ;;
  launchctl\\ bootout*) rm -f "$here/loaded" ;;
  launchctl\\ print*) [ -f "$here/loaded" ] ;;
  docker*\\ start\\ *) touch "$here/docker-tts" ;;
  docker*\\ stop\\ *) [ ! -f "$here/no-docker-tts" ] || { echo "No such container" >&2; exit 1; }
    rm -f "$here/docker-tts" ;;
  curl*) { [ -f "$here/docker-tts" ] || { [ -f "$here/loaded" ] \\
    && ! grep -qf "$here/unhealthy" "$here/loaded" 2>/dev/null; }; } && echo '{"ready": true}' ;;
  python*unittest*) echo "Ran 7 tests in 0.1s" >&2; [ ! -f "$here/tests-fail" ] ;;
esac
"""
POCKET_LABEL = "ai.sage.test-pocket"


def pocket(tmp_path: Path, monkeypatch, *args: str, tests_pass: bool = True, cached: bool = True):
    """Run pocket-on in a throwaway repo of the services, every tool it runs a fake; what ran.

    The label and the port are not the live TTS's either, should a real tool ever be reached.
    """
    services, tools = tmp_path / "repo" / PREFIX / "services", tmp_path / "tools"
    if not services.exists():
        services_repo(tmp_path)
    if cached:
        (tmp_path / "repo" / ".deploy" / "hf").mkdir(parents=True, exist_ok=True)
    tools.mkdir(exist_ok=True)
    for name in ("uv", "curl", "launchctl", "docker"):
        (tools / name).write_text(FAKE.replace("@TOOLS@", str(tools)))
        (tools / name).chmod(0o755)
    (tools / "ran").write_text("")
    (tools / "tests-fail").unlink(missing_ok=True)
    if not tests_pass:
        (tools / "tests-fail").touch()
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    done = make(services, tmp_path, "pocket-on", f"POCKET_LABEL={POCKET_LABEL}", "POCKET_PORT=1",
                f"COLIMA={tools}/docker --context colima", *args)
    # The Makefile reads the running services' tag (docker inspect) each time it is parsed.
    ran = (tools / "ran").read_text().splitlines()
    return done, [line for line in ran if not line.startswith("docker inspect ")]


def at(ran: list[str], needle: str) -> int:
    """Where the first command with ``needle`` in it ran."""
    return next(i for i, line in enumerate(ran) if needle in line)


def head(tmp_path: Path) -> str:
    return git(tmp_path / "repo", "rev-parse", "--short=7", "HEAD").strip()


def exported(tmp_path: Path, sha: str = "") -> Path:
    """Where pocket-on exports a commit (HEAD unless named): under the main checkout's .deploy."""
    return tmp_path / "repo" / ".deploy" / "tts" / (sha or head(tmp_path))


def test_pocket_on_runs_the_tts_from_an_export_of_one_commit(tmp_path, monkeypatch):
    services = services_repo(tmp_path)
    first = head(tmp_path)
    (services / "tts" / "app.py").write_text("# a later commit\n")
    git(tmp_path / "repo", "commit", "-qam", "later")
    done, _ = pocket(tmp_path, monkeypatch, f"SHA={first}")
    assert done.returncode == 0, done.stderr
    export = exported(tmp_path, first)
    assert (export / "tts" / "app.py").read_text() == ""  # the commit named, not the checkout
    # What the TTS runs on and what its lock needs: no other service, and no Makefile to run there.
    built = {".venv", ".built"}  # made there, once
    assert {p.name for p in export.iterdir()} - built == {"tts", "pyproject.toml", "uv.lock"}
    plist = plistlib.loads(
        (tmp_path / "Library" / "LaunchAgents" / f"{POCKET_LABEL}.plist").read_bytes())
    assert plist["ProgramArguments"] == [f"{export}/.venv/bin/python", "app.py"]
    assert plist["WorkingDirectory"] == f"{export}/tts"
    # The weights are shared: an export never holds, or fetches, its own.
    assert plist["EnvironmentVariables"]["HF_HOME"] == f"{tmp_path}/repo/.deploy/hf"


def test_pocket_on_never_rewrites_an_export(tmp_path, monkeypatch):
    # The running TTS may be in it.
    pocket(tmp_path, monkeypatch)
    export = exported(tmp_path)
    (export / "tts" / "app.py").write_text("# as it was exported\n")
    done, _ = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    assert (export / "tts" / "app.py").read_text() == "# as it was exported\n"


def test_pocket_on_runs_the_tts_tests_in_the_export_before_it_starts_the_agent(
        tmp_path, monkeypatch):
    done, ran = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    export, shared = exported(tmp_path), tmp_path / "repo" / ".deploy" / "hf"
    assert f"uv sync --no-default-groups --group tts --locked | {export} | {shared}" in ran
    tests = ran.index(f"python -m unittest -q test_app | {export}/tts | {shared}")
    # After the old TTS is stopped, so never two copies of the model; before the new one starts.
    assert at(ran, "docker --context colima stop reachy-sage-voice-tts-1") < tests
    assert at(ran, "launchctl bootout") < tests < at(ran, "launchctl bootstrap")


def test_pocket_on_runs_on_a_mac_that_has_no_docker_tts(tmp_path, monkeypatch):
    # The first real run, 2026-12-13: the container was long gone and its stop ended the deploy.
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "no-docker-tts").touch()
    done, ran = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    assert at(ran, "docker --context colima stop") < at(ran, "launchctl bootstrap")


def test_pocket_on_with_failing_tts_tests_starts_nothing_and_says_how_to_get_a_voice_back(
        tmp_path, monkeypatch):
    done, ran = pocket(tmp_path, monkeypatch, tests_pass=False)
    assert done.returncode != 0
    assert not [line for line in ran if "bootstrap" in line]
    assert "pocket-on SHA=" in done.stderr and "pocket-off" not in done.stderr  # it gives no voice


def test_pocket_on_without_the_shared_cache_refuses_before_it_fetches_or_stops_anything(
        tmp_path, monkeypatch):
    # The weights are 870 MB: the one-time move is by hand (docs/DEPLOYING.md), never a new fetch.
    done, ran = pocket(tmp_path, monkeypatch, cached=False)
    assert done.returncode != 0
    assert "no model cache" in done.stderr and "DEPLOYING.md" in done.stderr
    assert ran == [] and not (tmp_path / "repo" / ".deploy").exists()


def deploys(tmp_path: Path) -> list[str]:
    """Return the lines of the deploy log every deploy on this Mac adds to."""
    log = tmp_path / "Library" / "Logs" / "reachy-sage" / "DEPLOYS.log"
    return log.read_text().splitlines() if log.exists() else []


def test_pocket_on_refuses_a_dirty_tree(tmp_path, monkeypatch):
    services = services_repo(tmp_path)
    (services / "tts" / "app.py").write_text("# not committed\n")
    done, ran = pocket(tmp_path, monkeypatch)
    assert done.returncode != 0
    assert "dirty" in done.stderr
    assert ran == [] and not (tmp_path / "repo" / ".deploy" / "tts").exists()


def test_pocket_on_adds_a_line_to_the_deploy_log_only_when_the_tts_runs(tmp_path, monkeypatch):
    done, _ = pocket(tmp_path, monkeypatch, tests_pass=False)
    assert done.returncode != 0 and deploys(tmp_path) == []
    done, _ = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    (line,) = deploys(tmp_path)
    stamp = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    assert re.fullmatch(f"{stamp} deploy {head(tmp_path)} tts tests 7 pass", line)


def test_an_installs_pocket_on_runs_no_tests_says_so_and_still_waits_for_the_tts(
        tmp_path, monkeypatch):
    # make install passes SAGE_INSTALL=1: the commit's tests ran before it was published, and a
    # stranger's Mac does not run them again. The owner's own pocket-on keeps them (above).
    done, ran = pocket(tmp_path, monkeypatch, "SAGE_INSTALL=1", tests_pass=False)  # if they ran
    assert done.returncode == 0, done.stderr
    assert not [line for line in ran if "unittest" in line]
    assert "SAGE_INSTALL" in done.stdout and "not run" in done.stdout
    assert at(ran, "docker --context colima stop") < at(ran, "launchctl bootstrap")
    assert ran[at(ran, "launchctl bootstrap") + 1].startswith("curl ")  # it still waits for health
    (line,) = deploys(tmp_path)
    stamp = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    skipped = r"tts tests skipped \(SAGE_INSTALL\)"
    assert re.fullmatch(f"{stamp} deploy {head(tmp_path)} {skipped}", line)


def test_an_installs_pocket_on_still_brings_back_the_agent_that_ran_before(tmp_path, monkeypatch):
    done, _ = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    before = loaded(tmp_path)
    services = tmp_path / "repo" / PREFIX / "services"
    (services / "tts" / "app.py").write_text("# a later commit\n")
    git(tmp_path / "repo", "commit", "-qam", "later")
    (tmp_path / "tools" / "unhealthy").write_text(head(tmp_path) + "\n")
    done, ran = pocket(tmp_path, monkeypatch, "SAGE_INSTALL=1", "POCKET_WAIT_S=1")
    assert done.returncode != 0
    assert not [line for line in ran if "unittest" in line]
    assert loaded(tmp_path) == before


def test_pocket_on_keeps_the_last_three_exports_and_a_rollback_builds_nothing(
        tmp_path, monkeypatch):
    services, shas = services_repo(tmp_path), []
    for n in range(4):
        (services / "tts" / "app.py").write_text(f"# commit {n}\n")
        git(tmp_path / "repo", "commit", "-qam", f"commit {n}")
        shas.append(head(tmp_path))
        done, _ = pocket(tmp_path, monkeypatch)
        assert done.returncode == 0, done.stderr
    kept = lambda: {path.name for path in exported(tmp_path).parent.iterdir()}  # noqa: E731
    assert kept() == set(shas[1:])

    done, ran = pocket(tmp_path, monkeypatch, f"SHA={shas[1]}")  # the rollback: the oldest kept
    assert done.returncode == 0, done.stderr
    assert not [line for line in ran if line.startswith(("uv ", "python app.py fetch"))]
    assert at(ran, "unittest -q test_app") < at(ran, "launchctl bootstrap")  # still tested first
    plist = plistlib.loads(
        (tmp_path / "Library" / "LaunchAgents" / f"{POCKET_LABEL}.plist").read_bytes())
    assert plist["WorkingDirectory"] == f"{exported(tmp_path, shas[1])}/tts"
    assert deploys(tmp_path)[-1].endswith(f" deploy {shas[1]} tts tests 7 pass")
    # The export rolled back to is the newest again: the next deploy removes the oldest, not it.
    (services / "tts" / "app.py").write_text("# one more\n")
    git(tmp_path / "repo", "commit", "-qam", "one more")
    assert pocket(tmp_path, monkeypatch)[0].returncode == 0
    assert kept() == {shas[1], shas[3], head(tmp_path)}


def loaded(tmp_path: Path) -> str:
    """Return the folder of the agent launchd holds now."""
    return plistlib.loads((tmp_path / "tools" / "loaded").read_bytes())["WorkingDirectory"]


def test_failing_tts_tests_bring_back_the_agent_that_ran_before(tmp_path, monkeypatch):
    # Before, a failed gate left the robot mute until someone ran make pocket-off.
    services = services_repo(tmp_path)
    good = head(tmp_path)
    assert pocket(tmp_path, monkeypatch)[0].returncode == 0
    (services / "tts" / "app.py").write_text("# a commit whose tests fail\n")
    git(tmp_path / "repo", "commit", "-qam", "bad")
    done, ran = pocket(tmp_path, monkeypatch, tests_pass=False)
    assert done.returncode != 0
    assert "tests fail" in done.stderr and "running again" in done.stderr
    assert at(ran, "unittest -q test_app") < at(ran, "launchctl bootstrap")
    installed = tmp_path / "Library" / "LaunchAgents" / f"{POCKET_LABEL}.plist"  # the next login's
    assert loaded(tmp_path) == f"{exported(tmp_path, good)}/tts"
    assert plistlib.loads(installed.read_bytes())["WorkingDirectory"] == loaded(tmp_path)
    assert len(deploys(tmp_path)) == 1 and good in deploys(tmp_path)[0]


def test_a_tts_that_never_answers_is_replaced_by_the_agent_that_ran_before(tmp_path, monkeypatch):
    services = services_repo(tmp_path)
    good = head(tmp_path)
    assert pocket(tmp_path, monkeypatch)[0].returncode == 0
    (services / "tts" / "app.py").write_text("# a commit that never answers\n")
    git(tmp_path / "repo", "commit", "-qam", "bad")
    (tmp_path / "tools" / "unhealthy").write_text(f"{head(tmp_path)}\n")
    done, ran = pocket(tmp_path, monkeypatch, "POCKET_WAIT_S=2")
    assert done.returncode != 0
    assert "not healthy" in done.stderr and "running again" in done.stderr
    boots = [line.split(" | ")[0].split()[1] for line in ran if line.startswith("launchctl boot")]
    # The old one out, the new one in and out again, the old one back in.
    assert boots == ["bootout", "bootstrap", "bootout", "bootstrap"]
    installed = tmp_path / "Library" / "LaunchAgents" / f"{POCKET_LABEL}.plist"
    assert loaded(tmp_path) == f"{exported(tmp_path, good)}/tts"
    assert plistlib.loads(installed.read_bytes())["WorkingDirectory"] == loaded(tmp_path)
    assert len(deploys(tmp_path)) == 1 and good in deploys(tmp_path)[0]


def test_pocket_on_runs_after_sage_down_turned_the_job_off(tmp_path, monkeypatch):
    # Live 2026-12-14: make sage-down disables the job, and launchd loads no disabled job
    # ("Bootstrap failed: 5"), so pocket-on failed until someone ran launchctl enable by hand.
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "disabled").touch()
    done, ran = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    assert loaded(tmp_path) == f"{exported(tmp_path)}/tts"
    enabled = at(ran, f"launchctl enable gui/{os.getuid()}/{POCKET_LABEL}")
    assert enabled < at(ran, "launchctl bootstrap")


def test_stt_on_runs_the_speech_to_text_as_its_own_agent_and_leaves_docker_s_alone(
        tmp_path, monkeypatch):
    # make install on a new Mac: the TTS's script, with the STT's folder, label, port and log.
    services_repo(tmp_path)
    (tmp_path / "repo" / ".deploy" / "hf").mkdir(parents=True)
    pocket(tmp_path, monkeypatch)  # writes the fakes
    tools, services = tmp_path / "tools", tmp_path / "repo" / PREFIX / "services"
    (tools / "loaded").unlink()
    (tools / "ran").write_text("")
    done = make(services, tmp_path, "stt-on", "SAGE_INSTALL=1",
                f"COLIMA={tools}/docker --context colima")
    assert done.returncode == 0, done.stderr
    ran = (tools / "ran").read_text()
    out = tmp_path / "repo" / ".deploy" / "stt" / head(tmp_path)
    agent = tmp_path / "Library/LaunchAgents/ai.sage.reachy-stt.plist"
    plist = plistlib.loads(agent.read_bytes())
    assert plist["Label"] == "ai.sage.reachy-stt"
    assert plist["WorkingDirectory"] == f"{out}/stt"
    assert plist["EnvironmentVariables"]["PORT"] == "8781"
    assert plist["StandardOutPath"].endswith("/stt.log") and plist["KeepAlive"] is True
    assert "--group stt" in ran and "app.py fetch" in ran and "ai.sage.reachy-pocket" not in ran
    assert " stop " not in ran  # an STT in Docker keeps its port, and stt-on says so


def test_pocket_off_unloads_an_exports_agent_and_starts_no_docker_tts(tmp_path, monkeypatch):
    # pocket-off, and the root's make sage-up and sage-down, know the agent by its label and its
    # plist in ~/Library/LaunchAgents, never by the folder it runs: an export changes nothing.
    done, _ = pocket(tmp_path, monkeypatch)
    assert done.returncode == 0, done.stderr
    installed = tmp_path / "Library" / "LaunchAgents" / f"{POCKET_LABEL}.plist"
    assert installed.exists()
    tools = tmp_path / "tools"
    (tools / "ran").write_text("")
    done = make(tmp_path / "repo" / PREFIX / "services", tmp_path, "pocket-off",
                f"POCKET_LABEL={POCKET_LABEL}", "POCKET_PORT=1",
                f"COLIMA={tools}/docker --context colima")
    assert done.returncode == 0, done.stderr
    ran = [line.split(" | ")[0] for line in (tools / "ran").read_text().splitlines()]
    assert f"launchctl bootout gui/{os.getuid()}/{POCKET_LABEL}" in ran
    # Live 2026-12-14: the Docker TTS container is gone, and pocket-off still started it.
    assert not [line for line in ran if " start " in line]
    assert not installed.exists() and not (tools / "loaded").exists()
    assert exported(tmp_path).is_dir()  # the exports stay, for the next pocket-on


# The nightly speech-model tests (the root's make nightly-on): make status shows the last night


def test_status_shows_the_last_night_of_the_speech_model_tests(tmp_path):
    assert re.search(r"(?m)^status: nightly-last$", (APP / "Makefile").read_text())
    assert "never ran" in make(APP, tmp_path, "nightly-last").stdout
    log = tmp_path / "Library/Logs/reachy-sage/nightly.log"
    log.parent.mkdir(parents=True)
    log.write_text("2026-12-09T09:52:10Z pass (431 s)\n2026-12-10T09:51:02Z fail tts (388 s)\n")
    done = make(APP, tmp_path, "nightly-last")
    assert done.stdout == "nightly      2026-12-10T09:51:02Z fail tts (388 s)\n", done.stderr


# make env


@pytest.mark.skipif(sys.platform != "darwin", reason="ENV_FILE's default is the macOS one")
def test_env_writes_the_apps_own_dotenv_once_at_600(tmp_path):
    # The app's own answer, in a process of its own: conftest stubs env_files() here.
    target = Path(subprocess.run(
        [sys.executable, "-c", f"from {MAIN} import env_files; print(env_files()[0])"],
        cwd=APP, env={**os.environ, "HOME": str(tmp_path)}, check=True, capture_output=True,
        text=True).stdout.strip())
    assert str(target).startswith(str(tmp_path))
    assert make(APP, tmp_path, "env").returncode == 0
    assert target.read_text() == (APP / ".env.example").read_text()
    assert target.stat().st_mode & 0o777 == 0o600
    target.write_text("SAGE_VOICE_KERNEL_TOKEN=kept\n")
    assert make(APP, tmp_path, "env").returncode == 0
    assert target.read_text() == "SAGE_VOICE_KERNEL_TOKEN=kept\n"


# make deploy: the refusals, all before anything is exported or loaded


@needs_checkout
def test_deploy_refuses_a_dirty_tree(tmp_path):
    app = repo(tmp_path)
    (app / "README.md").write_text("changed\n")
    done = make(app, tmp_path, "deploy")
    assert done.returncode != 0
    assert "dirty" in done.stderr
    assert not (tmp_path / "repo/.deploy").exists()
    assert not (tmp_path / "Library/LaunchAgents").exists()


@needs_checkout
def test_deploy_refuses_a_sha_that_is_not_committed(tmp_path):
    app = repo(tmp_path)
    done = make(app, tmp_path, "deploy", "SHA=deadbeef")
    assert done.returncode != 0
    assert "not a commit" in done.stderr
    assert not (tmp_path / "repo/.deploy").exists()


@needs_checkout
def test_deploy_refuses_without_the_dotenv(tmp_path):
    app = repo(tmp_path, {"../../../../.gitignore": ".deploy/\n"})
    done = make(app, tmp_path, "deploy")
    assert done.returncode != 0
    assert "make env" in done.stderr
    assert not (tmp_path / "repo/.deploy").exists()


@needs_checkout
def test_deploy_refuses_when_deploy_is_not_ignored(tmp_path):
    app = repo(tmp_path)
    done = make(app, tmp_path, "deploy")
    assert done.returncode != 0
    assert ".deploy/" in done.stderr


class Up(http.server.BaseHTTPRequestHandler):
    """Every service make status asks, up: the one answer each of them reads as ready."""

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"state": "running", "backend_status": {"ready": True},
                                     "values": [7, 3], "ok": True, "ready": True}).encode())

    def log_message(self, *args):
        pass


def test_deploy_turns_the_job_on_before_it_loads_it():
    # Live 2026-12-19 (make install over a Sage that was down): make sage-down disables the job,
    # launchd loads no disabled job ("Bootstrap failed: 5"), and the deploy stopped at its last step.
    script = (APP / "deploy" / "deploy.sh").read_text()
    enable = script.find('launchctl enable "gui/$uid/$LABEL"')
    assert 0 < enable < script.find("launchctl bootstrap")


def deploy_up_to_launchd(tmp_path, monkeypatch, *args: str) -> subprocess.CompletedProcess:
    """Run make deploy in a throwaway repo, every service up, until it would touch launchd.

    What uv was asked to run is in ``tmp_path / "uv.log"``.
    """
    app = repo(tmp_path, {"../../../../.gitignore": ".deploy/\n"})
    tools = tmp_path / "tools"
    tools.mkdir()
    # uv sync gives the export this test run's python, and its tests pass; pgrep finds a hand-run
    # voice, which stops the deploy after the status check and before launchd.
    (tools / "uv").write_text(f"""#!/bin/sh
echo "$*" >> "{tmp_path}/uv.log"
case "$1" in
  sync) mkdir -p .venv/bin && printf '#!/bin/sh\\nexec "%s" "$@"\\n' "{sys.executable}" \\
    > .venv/bin/python && chmod +x .venv/bin/python ;;
  run) case "$*" in
    *sources.py*) for last; do :; done; exec "{sys.executable}" -I deploy/sources.py "$last" ;;
    *) echo "1 passed" ;; esac ;;
esac
""")
    (tools / "pgrep").write_text("#!/bin/sh\necho 1\n")
    for tool in tools.iterdir():
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    services = http.server.HTTPServer(("127.0.0.1", 0), Up)
    threading.Thread(target=services.serve_forever, daemon=True).start()
    # Every address make status asks goes to the fake, the robot's and this machine's too.
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{services.server_port}")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("TMPDIR", str(tmp_path))  # where the running voice writes its heartbeat
    now = time.time()
    (tmp_path / "reachy-sage-voice-motion.json").write_text(json.dumps({
        "pid": os.getpid(), "at": now,
        "layers": {"tts": {"layer": "voice.tts", "ok": False, "detail": "down", "since": now}}}))
    (tmp_path / "env").touch()
    try:
        return make(app, tmp_path, "deploy", f"ENV_FILE={tmp_path}/env", "LABEL=ai.sage.test-voice",
                    "REACHY_MINI_HOST=robot.invalid", *args)
    finally:
        services.shutdown()


@needs_checkout
def test_deploy_is_not_refused_for_what_the_voice_it_replaces_says_of_itself(tmp_path, monkeypatch):
    # Live 2026-12-14: the running voice had lost its TTS link, and the deploy that would have
    # replaced that voice was refused: make status reads the running voice's heartbeat too.
    done = deploy_up_to_launchd(tmp_path, monkeypatch)
    assert "pytest" in (tmp_path / "uv.log").read_text()  # the owner's deploy runs the tests
    assert re.search(r"(?m)^tts +up ", done.stdout), done.stdout + done.stderr  # still asked
    assert "something is down" not in done.stderr
    assert "already runs outside launchd" in done.stderr  # past the status check; nothing loaded
    assert not (tmp_path / "Library/LaunchAgents").exists()


@needs_checkout
def test_an_installs_deploy_runs_no_tests_says_so_and_still_asks_what_the_voice_needs(
        tmp_path, monkeypatch):
    # make install passes SAGE_INSTALL=1: the commit's tests ran in CI, and a stranger's Mac does
    # not run 1,300 of them again. Only the tests go: the status check and the rest stay.
    done = deploy_up_to_launchd(tmp_path, monkeypatch, "SAGE_INSTALL=1")
    asked = (tmp_path / "uv.log").read_text()
    assert "sync --locked" in asked and "pytest" not in asked
    assert "SAGE_INSTALL" in done.stdout and "not run" in done.stdout
    assert re.search(r"(?m)^tts +up ", done.stdout), done.stdout + done.stderr  # still asked
    assert "already runs outside launchd" in done.stderr  # and still one voice at a time


@needs_checkout
def test_the_export_carries_the_path_dependencies_the_lock_needs(tmp_path):
    # Live 2026-10-25: the export had only the app, so uv sync --locked found no sage_device.
    app = repo(tmp_path)
    out = tmp_path / "export"
    done = subprocess.run(["sh", "deploy/deploy.sh", "export", "HEAD", str(out)], cwd=app,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert (out / PREFIX / "pyproject.toml").is_file()
    assert path_sources()
    for path in path_sources():  # at the same relative path, so the lock's path still holds
        assert (out / PREFIX / path / "pyproject.toml").is_file(), path
        assert (out / PREFIX / path / "sage_device/__init__.py").is_file(), path


@needs_checkout
def test_the_export_needs_no_python_of_the_macs_own(tmp_path, monkeypatch):
    # A stock Mac's python3 is 3.9.6, with no tomllib: the export then left the path dependencies
    # out and said nothing. uv, which the deploy needs anyway, brings a Python that has it.
    app = repo(tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "python3").write_text("#!/bin/sh\necho \"No module named 'tomllib'\" >&2\nexit 1\n")
    (tools / "python3").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    out = tmp_path / "export"
    done = subprocess.run(["sh", "deploy/deploy.sh", "export", "HEAD", str(out)], cwd=app,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert (out / SHARED / "pyproject.toml").is_file(), done.stderr


# make release


def released(done: subprocess.CompletedProcess) -> set[str]:
    lines = done.stdout.splitlines()
    return {line.removeprefix("release: ") for line in lines if line.startswith("release: ")}


@needs_checkout
def test_release_refuses_a_version_mismatch(tmp_path):
    app = repo(tmp_path)
    assert make(app, tmp_path, "release", "DRY_RUN=1").returncode != 0  # no tag at all
    git(app, "tag", "voice/v9.9.9")
    done = make(app, tmp_path, "release", "DRY_RUN=1")
    assert done.returncode != 0
    assert f"voice/v{version()}" in done.stderr
    assert released(done) == set()


@needs_checkout
def test_release_ships_the_whitelist_only(tmp_path):
    app = repo(tmp_path, {
        ".env": "SAGE_VOICE_KERNEL_TOKEN=x\n",  # force-added: tracked or not, it never ships
        "index.html": "<p>hi</p>\n", "uv.lock": "", "LICENSE": "", "NOTICE": "",
        "reachy_sage_voice/__init__.py": "", "services/compose.yaml": "",
        "services/profiles/owner.npy": "", "services/profiles/recordings/turn-1.wav": "",
        "services/stt/test_app.py": "", "services/stt/fixtures/a.wav": "",
        "tests/test_x.py": "", "eval/recordings/a.wav": "", "recordings/b.wav": "",
        "bench/x.py": "", "docs/PLAN.md": "",
    })
    git(app, "tag", f"voice/v{version()}")
    done = make(app, tmp_path, "release", "DRY_RUN=1")
    assert done.returncode == 0, done.stderr
    files = released(done)
    assert {"README.md", "index.html", "LICENSE", "NOTICE", "pyproject.toml", "uv.lock",
            ".env.example", "Makefile", "reachy_sage_voice/__init__.py",
            "services/compose.yaml"} <= files
    assert not [f for f in files if f == ".env" or f.endswith(".wav") or "profiles" in f
                or f.startswith(("tests/", "eval/", "bench/", "docs/", "deploy/")) or "test_" in f]
    assert "DRY_RUN" in done.stdout


@needs_checkout
def test_release_vendors_the_path_dependencies(tmp_path):
    # The Space has no devices/common: the shared package ships inside, its path rewritten.
    app = repo(tmp_path, {"uv.lock": (APP / "uv.lock").read_text()})
    git(app, "tag", f"voice/v{version()}")
    done = make(app, tmp_path, "release", "DRY_RUN=1")
    assert done.returncode == 0, done.stderr
    files = released(done)
    assert {"vendor/sage_device/pyproject.toml", "vendor/sage_device/sage_device/__init__.py",
            "vendor/sage_device/sage_device/names.py"} <= files
    assert not [f for f in files if "test_" in f]
    for path in path_sources():
        assert f"vendored {path} as vendor/sage_device" in done.stdout


def test_the_wheel_carries_sage_device_and_installs_with_no_path_dependency(tmp_path):
    # The Space's pip install failed on sage-device: pip ignores [tool.uv.sources].
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}

    def run(*args: str) -> None:
        subprocess.run(args, cwd=APP, env=env, check=True, capture_output=True, timeout=300)

    run("uv", "build", "--wheel", "-q", "-o", str(tmp_path / "dist"))
    wheel = next((tmp_path / "dist").glob("*.whl"))
    import zipfile

    metadata = next(zipfile.Path(wheel).glob("*.dist-info")).joinpath("METADATA").read_text()
    assert "Requires-Dist: sage-device" not in metadata
    python = tmp_path / "venv/bin/python"
    run("uv", "venv", "-q", str(tmp_path / "venv"))
    run("uv", "pip", "install", "-q", "--no-deps", "--python", str(python), str(wheel))
    run(str(python), "-I", "-c", "import reachy_sage_voice, sage_device.names")


@needs_checkout
def test_release_refuses_an_export_that_names_a_home_folder(tmp_path):
    app = repo(tmp_path, {"reachy_sage_voice/x.py": "PATH = '/Users" + "/someone/x'\n"})
    git(app, "tag", f"voice/v{version()}")
    done = make(app, tmp_path, "release", "DRY_RUN=1")
    assert done.returncode != 0
    assert "reachy_sage_voice/x.py" in done.stderr


def test_the_export_is_tested_as_no_git_checkout():
    # Live 2026-10-23: the export sits in the main checkout's .deploy/, so git found that repo:
    # test_tracked saw an untracked dir and kernel_dir() picked the main checkout's kernel.
    script = (APP / "deploy" / "deploy.sh").read_text()
    test_line = next(line for line in script.splitlines() if "pytest" in line)
    assert "GIT_CEILING_DIRECTORIES" in test_line


@needs_checkout  # it takes a checkout away; the export (fa72e1b's deploy, live) has none to take
def test_with_no_git_checkout_the_tests_that_need_one_skip_and_the_rest_pass():
    # Live 2026-11-08: make deploy at 2dd8255 refused, since the nine throwaway-repo tests read the
    # checkout's file list (git ls-files) and the export has none. Same ceiling as deploy.sh.
    top = git(APP, "rev-parse", "--show-toplevel").strip()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs",
         "tests/test_deploy.py", "tests/test_tracked.py", "tests/test_hygiene.py",
         "-k", "not with_no_git_checkout"],
        cwd=APP, env={**os.environ, "GIT_CEILING_DIRECTORIES": top}, capture_output=True,
        text=True, timeout=240)
    assert done.returncode == 0, done.stdout[-3000:]
    # The twelve here and the three that list tracked files; off macOS (CI), the ENV_FILE one too.
    assert f"{15 + (sys.platform != 'darwin')} skipped" in done.stdout
