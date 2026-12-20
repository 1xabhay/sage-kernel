"""install.sh: from nothing but a Mac to `make install`, in one short script a person can read.

Host-only (make source): the image ships without install.sh. The script is never run for real: HOME is a
temporary folder and PATH holds only fakes of uname, brew, git, make and the rest. A fake answers the
questions the script asks (which system, which Python, whose clone) and logs every other call.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
STAMP = ROOT / "make" / "stamp.py"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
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
    ref = "main"  # what a clone gets when SAGE_REF is not set

    def script(self):
        return SCRIPT.read_text()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.bin, self.log = (Path(folder.name) / name for name in ("home", "bin", "log"))
        self.home.mkdir()
        self.bin.mkdir()
        self.clone = self.home / "sage-kernel"
        self.file = Path(folder.name) / "install.sh"
        self.file.write_text(self.script())

    def sh(self, tools=EVERY, **env):
        """Run install.sh on a Mac that has these tools; return (exit code, what it printed, what it ran)."""
        for tool in tools:
            (self.bin / tool).write_text(FAKE)
            (self.bin / tool).chmod(0o755)
        fake = {"FAKE_OS": "Darwin", "FAKE_ARCH": "arm64", "FAKE_XCODE": "0", "FAKE_PYTHON_OLD": "0", "FAKE_ORIGIN": ""}
        done = subprocess.run(["/bin/sh", str(self.file)], capture_output=True, text=True, check=False, cwd=self.home,
                              env={**fake, "HOME": str(self.home), "PATH": str(self.bin), "FAKE_LOG": str(self.log), **env})
        ran = self.log.read_text().splitlines() if self.log.exists() else []
        return done.returncode, done.stdout + done.stderr, ran

    def test_a_mac_with_only_homebrew_installs_the_tools_then_clones_then_runs_make_install(self):
        code, said, ran = self.sh(tools=("uname", "xcode-select", "brew", "git", "make"))
        self.assertEqual(code, 0, said)
        self.assertEqual(ran, ["brew install python colima docker docker-compose uv ollama",
                               f"git clone --branch {self.ref} {URL} {self.clone}",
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
        text = self.script()
        self.assertLessEqual(len(text.splitlines()), 45)
        self.assertRegex(text, r"(?m)^set -eu$")
        self.assertNotRegex(text, r"(?m)^[^#\n]*\bsudo\b")
        header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
        self.assertIn("No sudo", header)
        self.assertIn("sends nothing", header)
        self.assertRegex(text, rf"(?m)^REF=.*:-{re.escape(self.ref)}}} # .*release.*tag")


class Stamped(Bootstrap):
    """The copy a release carries: every test above again, and a clone gets the release's tag, not main."""

    ref = "v1.2.3"

    def stamp(self, tag):
        return subprocess.run([sys.executable, str(STAMP), tag], capture_output=True, text=True, check=False)

    def script(self):
        done = self.stamp(self.ref)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_only_the_ref_line_differs_from_the_script_in_the_repository(self):
        ours, theirs = SCRIPT.read_text().splitlines(), self.script().splitlines()
        self.assertEqual(len(ours), len(theirs))
        changed = [new for old, new in zip(ours, theirs) if old != new]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].startswith("REF="), changed)

    def test_a_tag_that_is_not_a_plain_version_is_refused_and_prints_no_script(self):
        for tag in ("", "main", "voice/v1.2.3", "v1.2", "v1.2.3$(id)", "v1.2.3\n"):
            with self.subTest(tag):
                done = self.stamp(tag)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, "")

    def test_the_workflow_runs_on_a_version_tag_and_leaves_a_draft(self):
        text = RELEASE.read_text()
        self.assertIn('tags: ["v*.*.*"]', text)
        self.assertNotRegex(text, r"branches:|pull_request|workflow_dispatch")
        self.assertIn('python3 make/stamp.py "$TAG"', text)
        for line in text.splitlines():
            if "gh release create" in line:
                self.assertIn("--draft", line)
            self.assertNotIn("--clobber", line)  # replacing an asset sets its download count to zero
            if "uses:" in line:
                self.assertRegex(line, r"@[0-9a-f]{40} # v")
        self.assertIn("gh release create", text)


if __name__ == "__main__":
    unittest.main()
