"""install.sh: from nothing but a Mac to `make install`, in one short script a person can read.

Host-only (make source): the image ships without install.sh. The script is never run for real: HOME is a
temporary folder and PATH holds only fakes of uname, brew, git, make and the rest. A fake answers the
questions the script asks (which system, which Python, whose clone) and logs every other call.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
URL = "https://github.com/1xabhay/sage-kernel"
BREW = "raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"
EVERY = ("uname", "xcode-select", "brew", "git", "make", "python3", "colima", "docker", "docker-compose", "uv", "ollama")
FAKE = """#!/bin/sh
case "${0##*/} $*" in
"uname -s") echo "$FAKE_OS"; exit ;;
"uname -m") echo "$FAKE_ARCH"; exit ;;
"xcode-select -p") exit "$FAKE_XCODE" ;;
python3\\ *) exit "$FAKE_PYTHON_OLD" ;;
git\\ *remote\\ get-url\\ origin) echo "$FAKE_ORIGIN"; exit ;;
esac
echo "${0##*/} $*" >> "$FAKE_LOG"
"""


@unittest.skipUnless((ROOT / "Makefile").exists(), "checks the source tree; the image ships without install.sh")
class Bootstrap(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.bin, self.log = (Path(folder.name) / name for name in ("home", "bin", "log"))
        self.home.mkdir()
        self.bin.mkdir()
        self.clone = self.home / "sage-kernel"

    def sh(self, tools=EVERY, **env):
        """Run install.sh on a Mac that has these tools; return (exit code, what it printed, what it ran)."""
        for tool in tools:
            (self.bin / tool).write_text(FAKE)
            (self.bin / tool).chmod(0o755)
        fake = {"FAKE_OS": "Darwin", "FAKE_ARCH": "arm64", "FAKE_XCODE": "0", "FAKE_PYTHON_OLD": "0", "FAKE_ORIGIN": ""}
        done = subprocess.run(["/bin/sh", str(SCRIPT)], capture_output=True, text=True, check=False, cwd=self.home,
                              env={**fake, "HOME": str(self.home), "PATH": str(self.bin), "FAKE_LOG": str(self.log), **env})
        ran = self.log.read_text().splitlines() if self.log.exists() else []
        return done.returncode, done.stdout + done.stderr, ran

    def test_a_mac_with_only_homebrew_installs_the_tools_then_clones_then_runs_make_install(self):
        code, said, ran = self.sh(tools=("uname", "xcode-select", "brew", "git", "make"))
        self.assertEqual(code, 0, said)
        self.assertEqual(ran, ["brew install python colima docker docker-compose uv ollama",
                               f"git clone --branch main {URL} {self.clone}",
                               f"make -C {self.clone} install"])
        places = [said.index(f"+ {step}") for step in ran]  # each step is printed before it runs
        self.assertEqual(places, sorted(places), said)

    def test_it_refuses_anything_but_macos_on_apple_silicon_and_runs_nothing(self):
        for system in ({"FAKE_OS": "Linux"}, {"FAKE_ARCH": "x86_64"}):
            with self.subTest(system):
                code, said, ran = self.sh(**system)
                self.assertNotEqual(code, 0)
                self.assertEqual(ran, [])
                self.assertEqual(len(said.splitlines()), 1, said)
                self.assertIn("Apple Silicon", said)

    def test_without_homebrew_it_prints_homebrews_own_install_line_and_runs_nothing(self):
        code, said, ran = self.sh(tools=[tool for tool in EVERY if tool != "brew"])
        self.assertNotEqual(code, 0)
        self.assertIn(BREW, said)
        self.assertEqual(ran, [])

    def test_without_the_xcode_tools_it_prints_how_to_get_them_and_runs_nothing(self):
        code, said, ran = self.sh(FAKE_XCODE="2")
        self.assertNotEqual(code, 0)
        self.assertIn("xcode-select --install", said)
        self.assertEqual(ran, [])

    def test_only_the_missing_tools_go_to_brew_install(self):
        code, said, ran = self.sh(tools=[tool for tool in EVERY if tool != "ollama"], FAKE_PYTHON_OLD="1")
        self.assertEqual(code, 0, said)
        self.assertEqual(ran[0], "brew install python ollama")

    def test_a_mac_that_has_every_tool_runs_no_brew_install(self):
        code, said, ran = self.sh()
        self.assertEqual(code, 0, said)
        self.assertEqual([step for step in ran if step.startswith("brew")], [])

    def test_a_clone_that_is_there_is_fetched_and_not_cloned_again(self):
        self.clone.mkdir()
        for origin in (URL, f"{URL}.git", "git@github.com:1xabhay/sage-kernel.git"):
            with self.subTest(origin):
                self.log.unlink(missing_ok=True)
                code, said, ran = self.sh(FAKE_ORIGIN=origin)
                self.assertEqual(code, 0, said)
                self.assertEqual(ran, [f"git -C {self.clone} fetch origin", f"make -C {self.clone} install"])

    def test_a_folder_that_is_not_this_repository_stops_it(self):
        self.clone.mkdir()
        for origin in ("", "https://github.com/someone/else"):
            with self.subTest(origin):
                code, said, ran = self.sh(FAKE_ORIGIN=origin)
                self.assertNotEqual(code, 0)
                self.assertIn(str(self.clone), said)
                self.assertEqual(ran, [])

    def test_the_robot_and_the_ref_are_passed_through(self):
        code, said, ran = self.sh(ROBOT="reachy-mini.local", SAGE_REF="kernel/v1.2.3")
        self.assertEqual(code, 0, said)
        self.assertEqual(ran, [f"git clone --branch kernel/v1.2.3 {URL} {self.clone}",
                               f"make -C {self.clone} install ROBOT=reachy-mini.local"])

    def test_it_is_short_strict_and_says_what_it_does_not_do(self):
        text = SCRIPT.read_text()
        self.assertLessEqual(len(text.splitlines()), 45)
        self.assertRegex(text, r"(?m)^set -eu$")
        self.assertNotRegex(text, r"(?m)^[^#\n]*\bsudo\b")
        header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
        self.assertIn("No sudo", header)
        self.assertIn("sends nothing", header)
        self.assertRegex(text, r"(?m)^REF=.*main.*# .*release.*tag")


if __name__ == "__main__":
    unittest.main()
