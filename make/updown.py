"""make sage-up and make sage-down: the whole of Sage, on or off.

Down turns each launchd job off with `launchctl disable`, which outlives a reboot, so a Sage that
was shut down stays down. Up turns them on again; the login job (ai.sage.up) then brings Sage back
after a reboot. Containers are started and stopped, never removed: the journal stays in its volume.

An install without Docker (STATE is there, make/native.py) has no container and no login job: the kernel and the
speech to text are launchd jobs too, and launchd brings each back at login.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

KERNEL = "sage-kernel-kernel-1"
SERVICES = ("reachy-sage-voice-searxng-1", "reachy-sage-voice-research-1", "reachy-sage-voice-stt-1")
OPTIONAL = SERVICES[:2]  # song research and its web search: Sage hears and speaks without them
JOBS = ("ai.sage.reachy-pocket", "ai.sage.reachy-voice")  # the TTS first: the voice speaks through it
LOGIN = "ai.sage.up"
# Without Docker: the kernel's state folder, whose presence says so, and its two jobs more.
STATE = Path.home() / "Library" / "Application Support" / "sage-kernel"
KERNEL_JOB, STT_JOB = "ai.sage.kernel", "ai.sage.reachy-stt"
PORTS = {KERNEL_JOB: 8776, STT_JOB: 8781, JOBS[0]: 8782}
# SAGE_DOCKER (the Makefile exports it). By default the colima context, named: the default context has fallen
# back before (2026-10-20).
DOCKER = tuple((os.environ.get("SAGE_DOCKER") or "docker --context colima").split())
HEALTHY_WITHIN_S = 120


def answers(run, job: str) -> bool:
    """Whether the job's service answers on its port: the kernel, asked with no token, says 401."""
    path, code = ("v1/health", "401") if job == KERNEL_JOB else ("health", "200")
    return run(["curl", "-s", "-m", "2", "-o", "/dev/null", "-w", "%{http_code}",
                f"http://127.0.0.1:{PORTS[job]}/{path}"], check=False).stdout.strip() == code


def load(run, agents: Path, uid: str, job: str, sleep=time.sleep) -> bool:
    """Turn a job on and load it if it is not loaded; True once its service answers (the voice has none to ask)."""
    run(["launchctl", "enable", f"gui/{uid}/{job}"])
    if run(["launchctl", "print", f"gui/{uid}/{job}"], check=False).returncode:  # not loaded yet
        run(["launchctl", "bootstrap", f"gui/{uid}", str(agents / f"{job}.plist")])
    for _ in range(HEALTHY_WITHIN_S if job in PORTS else 0):
        if answers(run, job):
            return True
        sleep(1)
    return job not in PORTS


def unload(run, uid: str, job: str, sleep=time.sleep) -> bool:
    """Unload a job; True once it is gone: launchd unloads after the command returns."""
    target = f"gui/{uid}/{job}"
    if not run(["launchctl", "print", target], check=False).returncode:
        run(["launchctl", "bootout", target], check=False)
        for _ in range(30):
            if run(["launchctl", "print", target], check=False).returncode:
                return True
            sleep(1)
        return False
    return True


def up(run, agents: Path, uid: str, sleep=time.sleep, native: bool = False) -> None:
    """Start the VM, the kernel and the services, wait until they are healthy, then load the jobs."""
    if native:
        for job in (KERNEL_JOB, STT_JOB, *JOBS):
            if not (agents / f"{job}.plist").exists():
                if job == JOBS[-1]:
                    continue  # no robot: make talk is the voice
                sys.exit(f"sage-up: {job} is not installed. Run: make install")
            if not load(run, agents, uid, job, sleep):
                sys.exit(f"sage-up: {job} does not answer after {HEALTHY_WITHIN_S} s. See: ~/Library/Logs/reachy-sage")
        print("sage: up. It comes back by itself after a reboot.")
        return
    for job in JOBS:
        if not (agents / f"{job}.plist").exists():
            sys.exit(f"sage-up: {job} was never installed. Run the voice app's make deploy (and its "
                     "services' make pocket-plist) first.")
    if run([*DOCKER, "info"], check=False).returncode:  # no daemon answers: the VM is Colima's to start, or nobody's
        if "colima" not in DOCKER:
            sys.exit(f"sage-up: Docker does not answer ({' '.join(DOCKER)} info). Start it, then make sage-up again.")
        run(["colima", "start"])
    started = []
    for name in (KERNEL, *SERVICES):
        if not run([*DOCKER, "start", name], check=False).returncode:
            started.append(name)
        elif name in OPTIONAL:
            print(f"sage-up: {name} did not start (optional): skipped. The voice services' make deploy makes it.")
        else:
            sys.exit(f"sage-up: there is no container {name}. Run make deploy (the kernel) and the voice "
                     "services' make deploy first.")
    for name in started:
        for _ in range(HEALTHY_WITHIN_S):
            if run([*DOCKER, "inspect", "-f", "{{.State.Health.Status}}", name], check=False).stdout.strip() == "healthy":
                break
            sleep(1)
        else:
            sys.exit(f"sage-up: {name} is not healthy after {HEALTHY_WITHIN_S} s. See: docker logs {name}")
    run(["launchctl", "enable", f"gui/{uid}/{LOGIN}"])  # loaded by launchd itself at the next login
    for job in JOBS:
        run(["launchctl", "enable", f"gui/{uid}/{job}"])
        if run(["launchctl", "print", f"gui/{uid}/{job}"], check=False).returncode:  # not loaded yet
            run(["launchctl", "bootstrap", f"gui/{uid}", str(agents / f"{job}.plist")])
    print("sage: up. It comes back by itself after a reboot.")


def down(run, uid: str, model: str = "", native: bool = False) -> None:
    """Back up the journal, turn the jobs off for good, stop the containers, and free the model."""
    if native:
        jobs, there = (KERNEL_JOB, STT_JOB, *JOBS), (STATE / "kernel.sqlite3").exists()
    else:
        alive = run([*DOCKER, "inspect", "-f", "{{.State.Running}}", KERNEL], check=False)
        jobs, there = JOBS, alive.returncode == 0 and alive.stdout.strip() == "true"
    if there and run(["make", "backup"], check=False).returncode:
        print("sage-down: the journal backup failed; the journal itself stays where it is.", file=sys.stderr)
    for job in (LOGIN, *reversed(jobs)):
        run(["launchctl", "disable", f"gui/{uid}/{job}"])
    for job in reversed(jobs):
        run(["launchctl", "bootout", f"gui/{uid}/{job}"], check=False)  # not loaded: nothing to do
    for name in () if native else (*SERVICES, KERNEL):
        run([*DOCKER, "stop", name], check=False)
    if model:
        run(["ollama", "stop", model], check=False)
    print("sage: down. It stays down across a reboot, until make sage-up.")


def _run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if check and done.returncode:
        sys.exit(f"{' '.join(command)}: {done.stderr.strip() or done.returncode}")
    return done


def _model() -> str:
    """SAGE_MODEL from the checkout's .env, the one the kernel was started with; "" when it names none."""
    try:
        lines = Path(".env").read_text().splitlines()
    except OSError:
        return ""
    return next((line.partition("=")[2].strip() for line in lines if line.startswith("SAGE_MODEL=")), "")


if __name__ == "__main__":
    home, user = Path.home() / "Library" / "LaunchAgents", str(os.getuid())
    if sys.argv[1:] == ["up"]:
        up(_run, home, user, native=STATE.exists())
    elif sys.argv[1:] == ["down"]:
        down(_run, user, _model(), native=STATE.exists())
    else:
        sys.exit("usage: updown.py up | down")
