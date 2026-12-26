"""make uninstall: undo make install, and keep what the person told Sage.

It copies the journal if the kernel is running, and stops if that fails. Then it unloads Sage's launchd jobs and
removes their plists, and stops and removes Sage's containers, if it is in Docker. Nothing else is deleted: the
memory, the backups and the settings stay, so make install brings the same Sage back. It ends with what was kept,
where, and the command that removes each. Safe to run twice.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import updown
from install import APP_ID, APPS, VOICE_SETTINGS, bin_dir, bundle_id, settings
from updown import DOCKER, KERNEL, KERNEL_JOB, STATE, STT_JOB

# What starts Sage again goes first, and the voice before the TTS it speaks through. make install loads up, voice
# and pocket; maintain and nightly are there only after make maintain-on and nightly-on, and need the rest.
JOBS = (updown.LOGIN, "ai.sage.nightly", "ai.sage.maintain", *reversed(updown.JOBS), STT_JOB, KERNEL_JOB)
# The Docker TTS is made only by the services' own make up, never by make install.
CONTAINERS = (*updown.SERVICES, "reachy-sage-voice-tts-1", KERNEL)
VOLUME = "sage-kernel_kernel-data"  # the journal, named outright in compose.yaml
VOICEPRINT = "reachy-sage-voice-profiles"


def uninstall(run, root: Path, agents: Path, voice_settings: Path, uid: str, wait=time.sleep,
              state: Path | None = None) -> None:
    """Copy the journal, unload the jobs, remove the containers, then say what was kept.
    `state`: the kernel's folder in an install without Docker; None: Docker."""
    if state:
        there = not run(["launchctl", "print", f"gui/{uid}/{KERNEL_JOB}"], check=False).returncode
    else:
        alive = run([*DOCKER, "inspect", "-f", "{{.State.Running}}", KERNEL], check=False)
        there = not alive.returncode and alive.stdout.strip() == "true"
    if there and run(["make", "backup"], check=False).returncode:
        sys.exit("make uninstall: the backup failed, so nothing was removed. See why with: make backup. To go on "
                 "without a new copy, run make sage-down, then make uninstall again: the memory stays.")
    for job in JOBS:
        if not updown.unload(run, uid, job, wait):
            sys.exit(f"make uninstall: {job} did not unload. Run make uninstall again; what is done is kept.")
        (agents / f"{job}.plist").unlink(missing_ok=True)
    if not state:
        containers(run)
    env = root / ".env"
    model = next(filter(None, (settings(file).get("SAGE_MODEL") for file in (env, root / ".env.example")
                               if file.exists())), "")
    if model:
        run(["ollama", "stop", model], check=False)  # out of memory, not off the disk
    volumes = [] if state else run([*DOCKER, "volume", "ls", "-q"]).stdout.split()
    print(kept(root, voice_settings, volumes, model, state))


def unlink(script: Path, bin_dir: Path) -> None:
    """Remove the `sage` and `sagek` links make install made; anything else by those names is another program's."""
    for at in (bin_dir / "sage", bin_dir / "sagek"):
        if at.is_symlink() and at.resolve() == script.resolve():
            at.unlink()


def remove_app(apps: Path) -> None:
    """Remove ~/Applications/Sage.app if it is ours (its bundle id); a Sage.app with another id is someone else's."""
    app = apps / "Sage.app"
    if not app.is_symlink() and bundle_id(app) == APP_ID:
        shutil.rmtree(app)
        print(f"uninstall: {app} removed")


def containers(run) -> None:
    """Stop and remove Sage's containers, never a volume."""
    there = run([*DOCKER, "ps", "-a", "--format", "{{.Names}}"], check=False)
    if there.returncode:
        sys.exit(f"make uninstall: Sage's launchd jobs are removed, but Docker does not answer ({' '.join(DOCKER)}), so "
                 "its containers are still there. Start Docker (colima start), then run make uninstall again.")
    for name in CONTAINERS:
        if name in there.stdout.split():
            run([*DOCKER, "stop", name])
            run([*DOCKER, "rm", name])  # never -v


def kept(root: Path, voice_settings: Path, volumes: list[str], model: str,
         state: Path | None = None) -> str:
    """What is still on this Mac, each with the command a person types to remove it; none of them is run here."""
    docker, backups, env = " ".join(DOCKER), root / ".backups", root / ".env"
    images = f"{docker} images --format '{{{{.Repository}}}}:{{{{.Tag}}}}'"
    lines = [(what, command) for there, what, command in (
        (state, f"Sage's memory, the folder {state}", f"rm -rf {shlex.quote(str(state))}"),
        (VOLUME in volumes, f"Sage's memory, the Docker volume {VOLUME}", f"{docker} volume rm {VOLUME}"),
        (VOICEPRINT in volumes, f"the voiceprint's Docker volume {VOICEPRINT} (empty if you never made one)",
         f"{docker} volume rm {VOICEPRINT}"),
        (backups.exists(), f"copies of the memory, {backups}", f"rm -rf {shlex.quote(str(backups))}"),
        (env.exists(), f"the kernel's settings, {env}", f"rm {shlex.quote(str(env))}"),
        (voice_settings.exists(), f"the voice's settings, {voice_settings}", f"rm {shlex.quote(str(voice_settings))}"),
        (not state, "Sage's Docker images", f"{images} | grep -E '^(sage-kernel|reachy-sage-[a-z]+):' | xargs {docker} rmi"),
        (True, "Sage's logs, ~/Library/Logs/reachy-sage", "rm -rf ~/Library/Logs/reachy-sage"),
        (True, f"this folder, {root}, with the speech models in .deploy (and the copies and settings in it, above)",
         f"rm -rf {shlex.quote(str(root))}"),
    ) if there]
    return "\n".join([
        f"sage: uninstalled. Its launchd jobs{'' if state else ' and containers'} are gone. make install brings the same Sage back.",
        "Kept, and how to remove each. There is no undo:",
        *(f"- {what}\n    {command}" for what, command in lines),
        "Left, because other things on this Mac may use them: Homebrew and its tools",
        "(uv, ollama, python)" if state else "(colima, docker, docker-compose, uv, ollama, python), ~/.docker/config.json,\n"
        "colima's VM (to stop it: colima stop)",
        f"and the Ollama model{f' (to remove it: ollama rm {model})' if model else ''}."])


def _run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run quietly, except the backup, whose reason for failing is the person's to read."""
    try:
        done = subprocess.run(command, capture_output=command[0] != "make", text=True, check=False)
    except FileNotFoundError:  # docker or ollama is already off this Mac
        done = subprocess.CompletedProcess(command, 127, "", f"{command[0]} not found")
    if check and done.returncode:
        sys.exit(f"make uninstall: stopped at `{' '.join(command)}`: {done.stderr.strip() or done.returncode}. "
                 "Run it again: what is done is kept.")
    return done


if __name__ == "__main__":
    uninstall(_run, Path.cwd(), Path.home() / "Library" / "LaunchAgents", VOICE_SETTINGS, str(os.getuid()),
              state=STATE if STATE.exists() else None)
    remove_app(APPS)
    if where := bin_dir():
        unlink(Path.cwd() / "bin" / "sage", where)
