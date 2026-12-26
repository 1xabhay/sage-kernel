"""make nightly: the speech-model tests, run while Sage is stopped (the ai.sage.nightly job).

The STT and TTS contract tests load the real speech models, and a second copy beside the live pet is
not allowed. So: wait for a quiet spell in the bot's log, stop Sage as make sage-down does, run the
voice services' make test-models, and start Sage again as make sage-up does, whatever happened in
between. One dated line a night goes to the log: pass, fail and the suite, or skipped and why.
"""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import live_models
import updown

SERVICES = ROOT / "devices" / "reachy-mini" / "apps" / "reachy_sage_voice" / "services"
TESTS = ["make", "-C", str(SERVICES), "test-models"]
POLL_S = 15
TIMEOUT_S = 1800  # per command: tests that hang must not keep Sage down


def night(run, agents: Path, uid: str, log: Path, lines=live_models.bot_log, now=time.time, sleep=time.sleep) -> int:
    """Run the tests if the night allows it, and log the result. 1 if they fail; Sage is started again regardless."""
    began, result = now(), "fail did not finish: is Sage up? (make sage-up)"
    try:
        result = _night(run, agents, uid, began, lines, now, sleep)
    finally:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as file:
            file.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now()))} {result} ({now() - began:.0f} s)\n")
    return int(result.startswith("fail"))


def _night(run, agents, uid, began, lines, now, sleep) -> str:
    if run(["launchctl", "print", f"gui/{uid}/{updown.JOBS[-1]}"], check=False).returncode:
        return "skipped Sage is down"  # the owner's make sage-down: starting it again is theirs to do
    for _ in range(2 * live_models.QUIET_S // POLL_S):
        heard = lines()
        if live_models.turned_since(heard, began):
            return "skipped the owner spoke"
        if live_models.quiet(heard, now(), live_models.QUIET_S):
            break
        sleep(POLL_S)
    else:
        return "skipped not quiet"
    try:
        updown.down(run, uid, updown._model(), native=updown.STATE.exists())
        done = run(TESTS, check=False)
    finally:
        updown.up(run, agents, uid, native=updown.STATE.exists())
    if not done.returncode:
        return "pass"
    print(done.stdout, done.stderr, sep="\n")
    # make echoes each suite's command and stops at the first that fails: the last one echoed.
    return "fail " + (re.findall(r"discover -s (\S+)", done.stdout) or ["test-models"])[-1]


def _run(command: list[str], check: bool = True, timeout: float = TIMEOUT_S) -> subprocess.CompletedProcess:
    """updown's runner, with an end: after ``timeout`` the command and all it started are killed."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               start_new_session=True)
    try:
        out, error = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        live_models.stop(process)
        out, error = "", f"no end after {timeout} s: stopped"
    except BaseException:  # interrupted: a model loaded by a test must not outlive this, beside the pet
        live_models.stop(process)
        raise
    done = subprocess.CompletedProcess(command, process.returncode, out, error)
    if check and done.returncode:
        sys.exit(f"{' '.join(command)}: {error.strip() or done.returncode}")
    return done


def _terminated(*_):
    sys.exit("nightly: terminated")  # an exception, so the finally above starts Sage again


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: nightly.py <log>")
    signal.signal(signal.SIGTERM, _terminated)
    sys.exit(night(_run, Path.home() / "Library" / "LaunchAgents", str(os.getuid()), Path(sys.argv[1])))
