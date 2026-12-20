"""make uninstall: undo make install, and keep what the person told Sage.

It copies the journal if the kernel is running, and stops if that fails. Then it unloads Sage's launchd jobs and
removes their plists, and stops and removes Sage's containers. Nothing else is deleted: the memory's volume, the
backups and the settings stay, so make install brings the same Sage back. It ends with what was kept, where, and
the command that removes each. Safe to run twice.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import updown
from install import VOICE_SETTINGS, settings
from updown import DOCKER, KERNEL

# What starts Sage again goes first, and the voice before the TTS it speaks through. make install loads up, voice
# and pocket; maintain and nightly are there only after make maintain-on and nightly-on, and need the rest.
JOBS = (updown.LOGIN, "ai.sage.nightly", "ai.sage.maintain", *reversed(updown.JOBS))
# The Docker TTS is made only by the services' own make up, never by make install.
CONTAINERS = (*updown.SERVICES, "reachy-sage-voice-tts-1", KERNEL)
VOLUME = "sage-kernel_kernel-data"  # the journal, named outright in compose.yaml
VOICEPRINT = "reachy-sage-voice-profiles"


def uninstall(run, root: Path, agents: Path, voice_settings: Path, uid: str, wait=time.sleep) -> None:
    """Copy the journal, unload the jobs, remove the containers, then say what was kept."""
    state = run([*DOCKER, "inspect", "-f", "{{.State.Running}}", KERNEL], check=False)
    if not state.returncode and state.stdout.strip() == "true" and run(["make", "backup"], check=False).returncode:
        sys.exit("make uninstall: the backup failed, so nothing was removed. See why with: make backup. To go on "
                 "without a new copy, run make sage-down, then make uninstall again: the memory stays in its volume.")
    for job in JOBS:
        target = ["launchctl", "print", f"gui/{uid}/{job}"]
        if not run(target, check=False).returncode:
            run(["launchctl", "bootout", f"gui/{uid}/{job}"], check=False)
            for _ in range(30):  # seconds: launchd unloads after the command returns
                if run(target, check=False).returncode:
                    break
                wait(1)
            else:
                sys.exit(f"make uninstall: {job} did not unload. Run make uninstall again; what is done is kept.")
        (agents / f"{job}.plist").unlink(missing_ok=True)
    there = run([*DOCKER, "ps", "-a", "--format", "{{.Names}}"], check=False)
    if there.returncode:
        sys.exit(f"make uninstall: Sage's launchd jobs are removed, but Docker does not answer ({' '.join(DOCKER)}), so "
                 "its containers are still there. Start Docker (colima start), then run make uninstall again.")
    for name in CONTAINERS:
        if name in there.stdout.split():
            run([*DOCKER, "stop", name])
            run([*DOCKER, "rm", name])  # never -v
    env = root / ".env"
    model = next(filter(None, (settings(file).get("SAGE_MODEL") for file in (env, root / ".env.example")
                               if file.exists())), "")
    if model:
        run(["ollama", "stop", model], check=False)  # out of memory, not off the disk
    volumes = run([*DOCKER, "volume", "ls", "-q"]).stdout.split()
    print(kept(root, voice_settings, volumes, model))


def kept(root: Path, voice_settings: Path, volumes: list[str], model: str) -> str:
    """What is still on this Mac, each with the command a person types to remove it; none of them is run here."""
    docker, backups, env = " ".join(DOCKER), root / ".backups", root / ".env"
    images = f"{docker} images --format '{{{{.Repository}}}}:{{{{.Tag}}}}'"
    lines = [(what, command) for there, what, command in (
        (VOLUME in volumes, f"Sage's memory, the Docker volume {VOLUME}", f"{docker} volume rm {VOLUME}"),
        (VOICEPRINT in volumes, f"the voiceprint's Docker volume {VOICEPRINT} (empty if you never made one)",
         f"{docker} volume rm {VOICEPRINT}"),
        (backups.exists(), f"copies of the memory, {backups}", f"rm -rf {shlex.quote(str(backups))}"),
        (env.exists(), f"the kernel's settings, {env}", f"rm {shlex.quote(str(env))}"),
        (voice_settings.exists(), f"the voice's settings, {voice_settings}", f"rm {shlex.quote(str(voice_settings))}"),
        (True, "Sage's Docker images", f"{images} | grep -E '^(sage-kernel|reachy-sage-[a-z]+):' | xargs {docker} rmi"),
        (True, "Sage's logs, ~/Library/Logs/reachy-sage", "rm -rf ~/Library/Logs/reachy-sage"),
        (True, f"this folder, {root}, with the speech models in .deploy (and the copies and settings in it, above)",
         f"rm -rf {shlex.quote(str(root))}"),
    ) if there]
    return "\n".join([
        "sage: uninstalled. Its launchd jobs and containers are gone. make install brings the same Sage back.",
        "Kept, and how to remove each. There is no undo:",
        *(f"- {what}\n    {command}" for what, command in lines),
        "Left, because other things on this Mac may use them: Homebrew and its tools",
        "(colima, docker, docker-compose, uv, ollama, python),",
        f"~/.docker/config.json, colima's VM (to stop it: colima stop) and the Ollama model{f' (to remove it: ollama rm {model})' if model else ''}."])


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
    uninstall(_run, Path.cwd(), Path.home() / "Library" / "LaunchAgents", VOICE_SETTINGS, str(os.getuid()))
