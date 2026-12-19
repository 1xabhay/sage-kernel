"""The app's and its services' Makefiles have the owner's standard targets.

Hygiene is exactly the gates; devices/reachy-mini's tests/test_conventions.py checks the same
once PR #10 lands.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
STANDARD = {"test", "lint", "imports", "vuln", "secrets", "up", "down", "hygiene"}
HYGIENE = ["lint", "imports", "vuln", "secrets", "test"]


def targets(makefile: Path) -> dict[str, list[str]]:
    """Each rule's name, mapped to its prerequisites (test_conventions.py's parser)."""
    rules = {}
    for line in makefile.read_text().splitlines():
        m = re.match(r"^([A-Za-z][\w-]*(?: [A-Za-z][\w-]*)*):(?!=)(.*)$", line)
        if m:
            for name in m[1].split():
                rules[name] = m[2].split()
    return rules


@pytest.mark.parametrize("project", [".", "services"])
def test_makefile_has_the_standard_targets(project):
    rules = targets(APP / project / "Makefile")
    assert rules.keys() >= STANDARD, f"missing: {sorted(STANDARD - rules.keys())}"
    assert rules["hygiene"] == HYGIENE


@pytest.mark.parametrize("has_it, starts", [(True, "caffeinate -i -s uv run"), (False, "uv run")])
def test_run_keeps_the_mac_awake_only_where_caffeinate_exists(tmp_path, has_it, starts):
    # On Linux the recipe began "-i -s uv run": the flags, without the command they belong to.
    if has_it:
        tool = tmp_path / "caffeinate"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
    ran = subprocess.run([shutil.which("make"), "-n", "run"], cwd=APP, capture_output=True,
                         text=True, env={"PATH": str(tmp_path), "HOME": str(tmp_path)}, timeout=60)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip().startswith(starts)


def test_down_keeps_the_volumes():
    for project in (".", "services"):
        recipes = [line for line in (APP / project / "Makefile").read_text().splitlines()
                   if line.startswith("\t")]
        assert not [line for line in recipes if re.search(r"down\b.*(-v\b|--volumes)", line)]


def dry_run(target: str) -> str:
    done = subprocess.run(["make", "-n", "-C", str(APP / "services"), target],
                          capture_output=True, text=True, check=True)
    return done.stdout


def test_the_services_commit_gate_loads_no_speech_model():
    # The commit gate runs `make test`: with the STT and TTS models in it, every commit to this
    # folder needed the live pet stopped. They run from test-models (nightly, and before a deploy).
    assert "-s research" in dry_run("test")
    assert "-s stt" not in dry_run("test") and "-s tts" not in dry_run("test")
    assert "-s stt" in dry_run("test-models") and "-s tts" in dry_run("test-models")
    assert "test_align" in dry_run("test")  # the word alignment is numpy alone


@pytest.mark.parametrize("args, ends", [
    ([], "-m reachy_sage_voice.local"),  # the Mac's microphone and speaker
    (["IN=a.wav", "OUT=reply.wav"], "-m reachy_sage_voice.local --in a.wav --out reply.wav")])
def test_talk_is_the_body_with_no_robot_on_devices_or_on_files(args, ends):
    ran = subprocess.run(["make", "-n", "talk", *args], cwd=APP, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    # Under `make test`, make also prints the directory it enters and leaves.
    (recipe,) = [line.strip() for line in ran.stdout.splitlines() if not line.startswith("make")]
    assert recipe.startswith("uv run python") and recipe.endswith(ends)
