"""make install ROBOT=<host>: from a fresh clone to a talking robot, in one command.

make install with no ROBOT: the same for a Mac with no robot. Nothing is asked of a robot, the token is
the one of the device named mac, and in place of the robot's voice and sage-up it readies the voice's
environment and says how to talk (make talk). Every deploy has already started what make talk needs;
sage-up would refuse, since it requires the robot's voice job.

A new install uses no Docker: the kernel and the speech to text are launchd jobs (make/native.py), like the
text to speech and the voice. An install that is in Docker stays in Docker, and nothing is moved.

It checks what must be there before anything is downloaded (the tools, the robot), writes the
two settings files with one new token, and then runs the targets a person would run by hand, in
order: the kernel, the speech to text (in Docker, song research too), the text to speech, the voice, and
sage-up. A second run keeps every setting that is there and deploys again.

What it cannot do for the person: install Homebrew's tools, switch the robot on and put it on the
same network, and allow "Local Network" for Python when macOS asks.
"""

from __future__ import annotations

import json
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from updown import DOCKER, STATE  # DOCKER: SAGE_DOCKER, by default the colima context

VOICE = "devices/reachy-mini/apps/reachy_sage_voice"
TOOLS = ("uv", "ollama")
DEVICE = "reachy"  # the robot's name in the kernel's SAGE_DEVICES
MAC = "mac"  # the body with no robot (make talk)
URLS = ("SAGE_VOICE_KERNEL_URL", "SAGE_VOICE_STT_URL", "SAGE_VOICE_TTS_URL")
PLACEHOLDER = "replace-with"
REPORT = ("Stuck? Send the last lines above, and it gets fixed for everyone: "
          "https://github.com/1xabhay/sage-kernel/issues/new?template=install.yml")
# No test suite runs on the person's Mac: CI ran them at the commit. Each deploy skips its tests for this,
# says so, and keeps its health checks; the owner's own deploys never pass it (docs/DEPLOYING.md).
SKIP = "SAGE_INSTALL=1"
# ponytail: the VM the author runs the services in; a guess for another Mac, never measured on one.
VM = ("colima", "start", "--cpu", "4", "--memory", "8")
DOCKER_CONFIG = Path.home() / ".docker" / "config.json"
VOICE_SETTINGS = Path.home() / "Library" / "Application Support" / "reachy_mini" / "sage_voice" / ".env"
APPS = Path.home() / "Applications"  # Sage.app goes here: no admin needed, and Spotlight and Launchpad find it
APP_ID = "ai.sage.app"  # app/mac/Info.plist: a Sage.app with another id is someone else's and is never replaced
PLUGINS = Path("/opt/homebrew/lib/docker/cli-plugins")  # where Homebrew puts compose; Docker does not look there

# The journal is copied before its kernel is replaced, and a copy that fails stops the install. With no kernel
# container none is replaced: a first install, or one after make uninstall, whose kept volume make backup cannot
# read without a running kernel.
BACKUP = ["sh", "-c", (f"if {' '.join(DOCKER)} inspect sage-kernel-kernel-1 > /dev/null 2>&1; then make backup; "
                       "else echo 'install: no kernel here to replace: no new copy of the memory is made'; fi")]

DOCKER_STEPS = (
    # A kernel that is there but stopped (after sage-down): make backup copies the journal through
    # a running kernel and refuses without one. On a first install there is none, and this is silent.
    ["sh", "-c", f"{' '.join(DOCKER)} start sage-kernel-kernel-1 > /dev/null 2>&1 || true"],
    # make up without its test run: the image of HEAD, the journal copied, then that image started.
    # A backup that fails stops here, so no kernel is replaced over an uncopied journal.
    ["make", "image"],
    BACKUP,
    ["sh", "-c", "SAGE_TAG=$(git rev-parse --short=12 HEAD) make up-tag"],
    ["make", "-C", f"{VOICE}/services", "deploy", "SHA=HEAD", SKIP])
NATIVE_STEPS = (["make", "native-on"], ["make", "-C", f"{VOICE}/services", "stt-on", SKIP])  # native-on copies the journal


def settings(file: Path) -> dict[str, str]:
    """Return the KEY=value lines of a settings file."""
    return dict(line.split("=", 1) for line in file.read_text().splitlines()
                if "=" in line and not line.lstrip().startswith("#"))


def fill(file: Path, values: dict[str, str]) -> None:
    """Set each key that is missing or empty; a value that is there is the owner's and is kept."""
    lines, have = file.read_text().splitlines(), settings(file)
    for key, value in values.items():
        if have.get(key, "").strip():
            continue
        at = next((i for i, line in enumerate(lines) if line.startswith(f"{key}=")), None)
        if at is None:
            lines.append(f"{key}={value}")
        else:
            lines[at] = f"{key}={value}"
    file.write_text("\n".join(lines) + "\n")
    file.chmod(0o600)


def token_for(root: Path, zone: str, device: str = DEVICE) -> str:
    """Return the device's token from the kernel's .env, written with a new one if there is no .env.

    A .env with no token for the robot is the owner's to edit; the Mac's own body is added to it.
    """
    env = root / ".env"
    if not env.exists():
        token = secrets.token_urlsafe(32)
        text = (root / ".env.example").read_text()
        placeholder = next(v for v in settings(root / ".env.example")["SAGE_DEVICES"].split("=") if PLACEHOLDER in v)
        env.touch(mode=0o600)
        env.write_text(text.replace(f"{DEVICE}={placeholder}", f"{device}={token}"))
        fill(env, {"SAGE_TZ": zone})
        return token
    have = [d.strip() for d in settings(env).get("SAGE_DEVICES", "").split(",") if d.strip()]
    devices = dict(d.split("=", 1) for d in have if "=" in d)
    if device == MAC:
        # A placeholder is in .env.example, so public: the kernel must never be given it as a token.
        keep = [d for d in have if PLACEHOLDER not in d]
        if PLACEHOLDER in devices.get(MAC, PLACEHOLDER):
            devices[MAC] = secrets.token_urlsafe(32)
            keep.append(f"{MAC}={devices[MAC]}")
        if keep != have:
            lines = env.read_text().splitlines()
            at = next((i for i, line in enumerate(lines) if line.startswith("SAGE_DEVICES=")), len(lines))
            lines[at:at + 1] = ["SAGE_DEVICES=" + ",".join(keep)]
            env.write_text("\n".join(lines) + "\n")
            env.chmod(0o600)
        return devices[MAC]
    if PLACEHOLDER in devices.get(device, PLACEHOLDER):
        sys.exit(f"make install: {env} has no token for the robot. Add {DEVICE}=<32 or more random characters> "
                 "to its SAGE_DEVICES, or move the file away to have a new one written.")
    return devices[device]


def in_docker(run, root: Path, which) -> bool:
    """Whether a Sage is in Docker here already. Its journal's volume says so; with Docker not answering (its VM
    is off), the settings a first install wrote do. The folder of a native install settles it before either."""
    if STATE.exists() or not which("docker"):
        return False
    if not run([*DOCKER, "volume", "inspect", "sage-kernel_kernel-data"], check=False).returncode:
        return True
    return (root / ".env").exists() and run([*DOCKER, "info"], check=False).returncode != 0


def docker_ready(run, which) -> None:
    """Compose and a daemon that answer, the VM started if it is Colima's; or exit saying what to install."""
    compose = [*DOCKER, "compose", "version"]  # a plugin: it answers without a daemon
    found = not run(compose, check=False).returncode
    if not found and (PLUGINS / "docker-compose").exists() and not DOCKER_CONFIG.exists():  # never edits the owner's
        DOCKER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        DOCKER_CONFIG.write_text(json.dumps({"cliPluginsExtraDirs": [str(PLUGINS)]}) + "\n")
        found = not run(compose, check=False).returncode
    if not found:
        sys.exit('make install: `docker compose` does not answer. Install with: brew install docker-compose, then '
                 'add what Homebrew prints to ~/.docker/config.json: "cliPluginsExtraDirs": '
                 '["/opt/homebrew/lib/docker/cli-plugins"]')
    if run([*DOCKER, "info"], check=False).returncode:
        if "colima" not in DOCKER or not which("colima"):
            sys.exit(f"make install: Docker does not answer at `{' '.join(DOCKER)}`. Start it, or: brew install colima")
        run(list(VM))

def link(script: Path, bin_dir: Path, which=shutil.which) -> str:
    """Link bin/sage into bin_dir as `sage`, or as `sagek` when another program's sage is there or on PATH
    (SageMath): never over it. Returns the command to type; with both names taken, the script's full path."""
    for name in ("sage", "sagek"):
        at, found = bin_dir / name, which(name)
        if at.is_symlink() and at.resolve() == script.resolve():
            return name  # ours already
        if not os.path.lexists(at) and not (found and Path(found).resolve() != script.resolve()):
            at.symlink_to(script)
            if name != "sage":
                print(f"install: another `sage` is on this Mac and is kept; this one is `{name}`")
            return name
    print(f"install: `sage` and `sagek` are both taken, so nothing was linked; the command is {script}")
    return str(script)


def bundle_id(app: Path) -> str:
    """The app's CFBundleIdentifier, or "" when it has none that can be read."""
    try:
        with (app / "Contents" / "Info.plist").open("rb") as file:
            return str(plistlib.load(file).get("CFBundleIdentifier", ""))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return ""


def mac_app(root: Path, sage: str = "sage", apps: Path | None = None) -> bool:
    """Build Sage.app here (app/mac/build.sh: swiftc and an ad-hoc signature, no download, so no quarantine) and put
    it in ~/Applications, over an older one of ours only. True when it is there; a build that fails stops nothing."""
    target = (apps or APPS) / "Sage.app"
    if os.path.lexists(target) and (target.is_symlink() or bundle_id(target) != APP_ID):
        print(f"install: {target} is another app, so it is kept and Sage's app was not put there")
        return False
    with tempfile.TemporaryDirectory() as build:
        if subprocess.run(["sh", str(root / "app" / "mac" / "build.sh"), build], capture_output=True,
                          check=False).returncode:
            print(f"install: the Sage app could not be built; talk with `{sage} talk` instead")
            return False
        shutil.rmtree(target, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(Path(build) / "Sage.app", target, symlinks=True)
    return True


def bin_dir() -> Path | None:
    """Homebrew's bin, on every Homebrew user's PATH; SAGE_BIN_DIR overrides it. None with neither."""
    if os.environ.get("SAGE_BIN_DIR"):
        return Path(os.environ["SAGE_BIN_DIR"])
    brew = shutil.which("brew")
    prefix = subprocess.run([brew, "--prefix"], capture_output=True, text=True, check=False).stdout.strip() if brew else ""
    return Path(prefix) / "bin" if prefix else None


def install(run, root: Path, voice_settings: Path, robot: str, which=shutil.which, zone: str = "",
            wait=time.sleep, sage: str = "sage") -> None:
    """Check, write the settings, then deploy each part in order; stop at the first step that fails."""
    missing = [tool for tool in TOOLS if not which(tool)]
    if missing:
        sys.exit(f"make install: {', '.join(missing)} not found. Install with: brew install {' '.join(missing)}")
    env = root / ".env"
    if robot and env.exists():
        token_for(root, zone)  # refuses here, before anything runs, if it holds no token for the robot
    status = f"http://{robot}:8000/api/daemon"
    if robot and run(["curl", "-sf", "-m", "10", "-o", "/dev/null", f"{status}/status"], check=False).returncode:
        sys.exit(f"make install: no robot answers at {robot}. Is it switched on, on this network, and is "
                 f"that its name? (make install ROBOT=<host>; macOS may ask to allow Local Network.)")
    docker = in_docker(run, root, which)
    if docker:
        print("install: a Sage in Docker is here: it stays in Docker, with its memory")
        docker_ready(run, which)
    else:
        STATE.mkdir(parents=True, exist_ok=True)  # says from here on that this install is native
        STATE.chmod(0o700)
    token = token_for(root, zone, DEVICE if robot else MAC)
    if not voice_settings.exists():
        voice_settings.parent.mkdir(parents=True, exist_ok=True)
        voice_settings.touch(mode=0o600)
        voice_settings.write_text((root / VOICE / ".env.example").read_text())
    example = settings(root / VOICE / ".env.example")
    fill(voice_settings, {"SAGE_VOICE_KERNEL_TOKEN": token, "REACHY_MINI_HOST": robot} if robot
         else {"SAGE_VOICE_LOCAL_TOKEN": token, **{key: example[key] for key in URLS}})
    (root / ".deploy" / "hf").mkdir(parents=True, exist_ok=True)  # pocket-on refuses without the shared cache
    model = settings(env).get("SAGE_MODEL") or settings(root / ".env.example")["SAGE_MODEL"]
    # Recall by meaning: the owner's SAGE_EMBED_MODEL, empty for off; an .env from before it has the default.
    embed = settings(env).get("SAGE_EMBED_MODEL", settings(root / ".env.example")["SAGE_EMBED_MODEL"]).strip()
    answers = ["sh", "-c", "ollama list > /dev/null 2>&1"]
    if run(answers, check=False).returncode:  # Homebrew's Ollama does not run until it is started
        if which("brew"):
            run(["brew", "services", "start", "ollama"], check=False)
        for _ in range(30):  # seconds: the server answers within a few of its start
            if not run(answers, check=False).returncode:
                break
            wait(1)
        else:
            sys.exit("make install: Ollama does not answer. Start it in another terminal with: ollama serve "
                     "(or open the Ollama app), then run make install again: what is done is kept.")
    body = [["make", "-C", VOICE, "deploy", SKIP], ["make", "sage-up"]] if robot else [["uv", "sync", "--directory", VOICE]]
    kernel = DOCKER_STEPS if docker else NATIVE_STEPS  # its last step is the speech to text
    # Sizes: what CI's clean Mac downloaded (install.yml, 2026-12-24).
    parts = (("the language models (2.4 GB, the longest wait)",
              [["ollama", "pull", model], *([["ollama", "pull", embed]] if embed else [])]),
             ("Sage's memory (a few MB)",
              [*([["curl", "-sf", "-m", "30", "-o", "/dev/null", "-X", "POST", f"{status}/start?wake_up=false"]]
                 if robot else []),  # the voice wakes it
               *kernel[:-1]]),
             (("hearing and speaking (1.8 GB). A line that says tests are not run is expected: they ran before "
               "this version was published"), [kernel[-1], ["make", "-C", f"{VOICE}/services", "pocket-on", SKIP]]),
             ("the voice (1.5 GB)" if not robot else "the robot's voice", body))
    print(f"Sage downloads about 6 GB in {len(parts)} steps: 15 to 40 minutes on home Wi-Fi. "
          "If it stops, run it again: what is done is kept.", flush=True)
    for number, (name, steps) in enumerate(parts, 1):
        print(f"\nStep {number} of {len(parts)}: {name}", flush=True)
        for step in steps:
            print(f"install: {' '.join(step)}", flush=True)
            run(step)
    # The first reply would load the model cold: 5 to 20 s of silence. Load it now and keep it 30 minutes; best effort.
    print("install: loading the language model, so the first reply comes quickly", flush=True)
    run(["curl", "-s", "-m", "120", "-o", "/dev/null", "http://127.0.0.1:11434/api/generate",
         "-d", json.dumps({"model": model, "keep_alive": "30m"})], check=False)
    app = not robot and sys.platform == "darwin" and mac_app(root, sage)  # the voice on this Mac: not for a robot
    print("sage: installed and up. Say hello to your robot." if robot else
          f"sage: installed. {'Open Sage from Applications, or type' if app else 'To talk to it, type'} this, "
          f"with headphones for the first try:\n  {sage} talk")


def _run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run with the terminal's own output: the downloads and builds show their progress."""
    done = subprocess.run(command, check=False)
    if check and done.returncode:
        sys.exit(f"make install: stopped at `{' '.join(command)}` ({done.returncode}). Fix that and run it "
                 "again: what is done is kept.")
    return done


def _zone() -> str:
    """The Mac's time zone as an IANA name, or "" (the kernel then keeps UTC)."""
    parts = Path("/etc/localtime").resolve().parts
    return "/".join(parts[parts.index("zoneinfo") + 1:]) if "zoneinfo" in parts else ""


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("usage: make install, or with a robot: make install ROBOT=<its host name or address>")
    where = bin_dir()
    script = Path.cwd() / "bin" / "sage"
    try:
        install(_run, Path.cwd(), VOICE_SETTINGS, "".join(sys.argv[1:]), zone=_zone(),
                sage=link(script, where) if where else str(script))
    except SystemExit as stop:
        sys.exit(f"{stop.code}\n{REPORT}" if isinstance(stop.code, str) else stop.code)
