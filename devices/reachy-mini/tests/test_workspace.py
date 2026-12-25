"""The workspace stays coherent: its members exist and no device speaks protocol v0."""

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Sage's protocol v0; split so this file does not match itself. Cloudflare's own Turnstile API is
# also at version 0 under that path (devices/web-intake): that is not Sage's protocol.
V0 = re.compile(rb"(?<!turnstile)/v" + b"0/")


def test_no_tracked_file_under_devices_speaks_protocol_v0():
    files = subprocess.run(
        ["git", "ls-files", "-z", "--", "."],
        cwd=ROOT.parent,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    hits = [f.decode() for f in files if f and V0.search((ROOT.parent / f.decode()).read_bytes())]
    assert hits == []


def test_workspace_sources_exist():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    for name in project["tool"]["uv"]["sources"]:
        app = ROOT / "apps" / name.replace("-", "_")
        assert (app / "pyproject.toml").is_file(), app
