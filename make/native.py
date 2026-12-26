"""The kernel without Docker: the LaunchAgent ai.sage.kernel, on an export of one commit.

  native.py on <commit>                make native-on: export, copy the journal, load the job, wait for an answer
  native.py serve <settings file>      what launchd runs, inside the sandbox below

Its journal is in STATE (updown.py), a folder only this user can open. That folder is also what makes an install
native: with it there, every make target acts on it; without it, on Docker.
"""

from __future__ import annotations

import fcntl
import os
import plistlib
import runpy
import shutil
import sys
import threading
import time
from pathlib import Path

import updown
from updown import KERNEL_JOB, STATE

LOG = Path.home() / "Library" / "Logs" / "reachy-sage" / "kernel.log"
LOG_LIMIT = 5_000_000  # bytes; one older part is kept beside it
# In place of the container's read-only root: writes go to STATE and the log, nothing in the home folder can be read
# but what the kernel is made of, and no other program starts. Not in its place: a limit on memory or processes.
SANDBOX = """(version 1)(allow default)
(deny file-write*)
(allow file-write* (subpath (param "STATE")) (literal (param "LOG")) (literal (param "OLD")) (literal "/dev/null"))
(deny file-read-data (subpath (param "HOME")))
(allow file-read-data (subpath (param "APP")) (subpath (param "STATE")) (subpath (param "PYTHON"))
  (literal (param "ENV")) (literal (param "LOG")))
(deny process-exec*)
(allow process-exec* (subpath (param "PYTHON")))"""


def job(app: Path, root: Path, state: Path, log: Path) -> dict:
    """The LaunchAgent. It names the settings file and holds none of it: tokens stay in .env, mode 600."""
    python = app / ".venv" / "bin" / "python"
    paths = {"STATE": state, "LOG": log, "OLD": f"{log}.old", "HOME": Path.home(), "APP": app,
             "PYTHON": python.resolve().parents[1], "ENV": root / ".env"}
    return {
        "Label": KERNEL_JOB,
        "ProgramArguments": ["/usr/bin/sandbox-exec", "-p", SANDBOX,
                             *(word for key, path in paths.items() for word in ("-D", f"{key}={path}")),
                             str(python), str(app / "make" / "native.py"), "serve", str(root / ".env")],
        "WorkingDirectory": str(app),
        "EnvironmentVariables": {"SAGE_DEVICE_BIND": "127.0.0.1", "SAGE_DEVICE_PORT": str(updown.PORTS[KERNEL_JOB]),
                                 "SAGE_STATE_DIR": str(state), "SAGE_LOG": str(log), "TMPDIR": str(state),
                                 "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10, "ProcessType": "Interactive",
        "Umask": 0o77, "StandardOutPath": str(log), "StandardErrorPath": str(log),
    }


def on(run, root: Path, agents: Path, state: Path, commit: str, uid: str, log: Path, wait=time.sleep) -> None:
    """Export `commit`, copy the journal, then put that kernel in place of the one that runs."""
    sha = run(["git", "-C", str(root), "rev-parse", "--short=12", "--verify", f"{commit}^{{commit}}"]).stdout.strip()
    app = root / ".deploy" / "kernel" / sha
    if not app.exists():  # never rewritten: a kernel may be running from it. ponytail: never pruned, under 1 MB each
        part = app.with_name(f"{sha}.tmp")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        run(["bash", "-o", "pipefail", "-c", 'git -C "$1" archive "$2" sage make/native.py make/updown.py | tar -x -C "$3"',
             "-", str(root), sha, str(part)])
        # uv's own Python 3.12, as the speech services use: brew's changes version under a running kernel.
        run(["uv", "venv", "-q", "--no-project", "--managed-python", "--python", "3.12", str(part / ".venv")])
        part.rename(app)
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o700)
    if (state / "kernel.sqlite3").exists():
        run(["make", "backup"])
    if not updown.unload(run, uid, KERNEL_JOB, wait):
        sys.exit(f"native-on: {KERNEL_JOB} did not unload. Run it again.")
    if updown.answers(run, KERNEL_JOB):
        sys.exit("native-on: another kernel answers on 127.0.0.1:8776, so this one was not started. Stop that one first.")
    log.parent.mkdir(parents=True, exist_ok=True)
    agents.mkdir(parents=True, exist_ok=True)
    (agents / f"{KERNEL_JOB}.plist").write_bytes(plistlib.dumps(job(app, root, state, log)))
    if not updown.load(run, agents, uid, KERNEL_JOB, wait):
        sys.exit(f"native-on: the kernel of {sha} does not answer. Its log: {log}\n"
                 f"To go back to one that ran: make native-on SHA=<one of {app.parent}>")
    with (log.parent / "DEPLOYS.log").open("a") as deploys:
        deploys.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} native-on {sha} kernel\n")
    print(f"native-on: the kernel of {sha} answers on 127.0.0.1:8776; its memory is in {state}")


def settings(file: Path) -> None:
    """Put the settings file in the environment as compose.yaml does: what is set there already wins, and an
    empty value is no value. Docker's name for this Mac, in .env.example, is this Mac. SAGE_EMBED_MODEL is
    all-minilm unless the file names it: there, empty is the owner's way to turn recall by meaning off."""
    named = set()
    for line in file.read_text().splitlines():
        key, equals, value = line.partition("=")
        value = value.strip().strip("\"'").replace("host.docker.internal", "127.0.0.1")
        if equals and not key.lstrip().startswith("#"):
            named.add(key.strip())
            if value:
                os.environ.setdefault(key.strip(), value)
    os.environ.setdefault("SAGE_MODEL_URL", "http://127.0.0.1:11434")
    os.environ.setdefault("SAGE_MODEL", "qwen3:4b-instruct")
    if "SAGE_EMBED_MODEL" not in named:
        os.environ.setdefault("SAGE_EMBED_MODEL", "all-minilm")


def trim(out: int, log: Path, limit: int = LOG_LIMIT) -> None:
    """Empty a log over its limit, its last part kept as <log>.old. launchd itself has no limit."""
    if os.fstat(out).st_size > limit:
        shutil.copyfile(log, f"{log}.old")
        os.ftruncate(out, 0)


def serve(file: Path) -> None:
    """Run the kernel in this process: the sandbox lets it start no other."""
    settings(file)
    fcntl.fcntl(2, fcntl.F_SETFL, fcntl.fcntl(2, fcntl.F_GETFL) | os.O_APPEND)  # so an emptied log starts at 0

    def hourly():
        while True:
            trim(2, Path(os.environ["SAGE_LOG"]))
            time.sleep(3600)
    threading.Thread(target=hourly, daemon=True).start()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.argv = ["sage"]
    runpy.run_module("sage", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["on"] and len(sys.argv) == 3:
        if not STATE.exists():  # made here, it would turn an install in Docker into one with no memory
            sys.exit("native-on: no Sage without Docker is on this Mac. For a new one: make install")
        on(updown._run, Path.cwd(), Path.home() / "Library" / "LaunchAgents", STATE, sys.argv[2], str(os.getuid()), LOG)
    elif sys.argv[1:2] == ["serve"] and len(sys.argv) == 3:
        serve(Path(sys.argv[2]))
    else:
        sys.exit("usage: native.py on <commit> | serve <settings file>")
