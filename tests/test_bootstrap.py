"""install.sh: from nothing but a Mac to `make install`, in one short script a person can read.

Host-only (make source): the image ships without install.sh. The script is never run for real: HOME is a
temporary folder and PATH holds only fakes of uname, brew, git, make and the rest. A fake answers the
questions the script asks (which system, which Python, whose clone) and logs every other call. Update is
the one class with the real git and make, on throwaway repositories in that folder.
"""

import re
import shutil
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
EVERY = ("uname", "xcode-select", "df", "sysctl", "brew", "git", "make", "python3", "uv", "ollama")
GB = 1024 ** 3
FAKE = """#!/bin/sh
case "${0##*/} $*" in
"uname -s") echo "$FAKE_OS"; exit ;;
"uname -m") echo "$FAKE_ARCH"; exit ;;
"xcode-select -p") exit "$FAKE_XCODE" ;;
"brew shellenv") echo "export PATH=\\"${0%/*}:\\$PATH\\""; exit ;;
"df -Pk "*) printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/disk3s5 1 1 %s 1%%%% /\\n' "$FAKE_FREE_KB"; exit ;;
"sysctl -n hw.memsize") echo "$FAKE_MEMORY"; exit ;;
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
        if not (self.bin / "grep").exists():
            (self.bin / "grep").symlink_to(shutil.which("grep"))  # the real one: install.sh reads ~/.zprofile with it
        fake = {"FAKE_OS": "Darwin", "FAKE_ARCH": "arm64", "FAKE_XCODE": "0", "FAKE_PYTHON_OLD": "0", "FAKE_ORIGIN": "",
                "FAKE_FREE_KB": str(100 * GB // 1024), "FAKE_MEMORY": str(16 * GB),
                "SAGE_BREW": str(self.home / "no-brew")}  # never this Mac's own Homebrew
        done = subprocess.run(["/bin/sh", str(self.file)], capture_output=True, text=True, check=False, cwd=self.home,
                              env={**fake, "HOME": str(self.home), "PATH": str(self.bin), "FAKE_LOG": str(self.log), **env})
        ran = self.log.read_text().splitlines() if self.log.exists() else []
        return done.returncode, done.stdout + done.stderr, ran

    def test_a_mac_with_only_homebrew_installs_the_tools_then_clones_then_runs_make_install(self):
        code, said, ran = self.sh(tools=("uname", "xcode-select", "df", "sysctl", "brew", "git", "make"))
        self.assertEqual(code, 0, said)
        self.assertEqual(ran, ["brew install python uv ollama",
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

    def test_a_fresh_homebrew_that_is_not_on_path_is_found_and_added_to_zprofile_once(self):
        brew = self.home / "opt" / "homebrew" / "bin" / "brew"  # Apple Silicon's place, given as SAGE_BREW
        brew.parent.mkdir(parents=True)
        brew.write_text(FAKE)
        brew.chmod(0o755)
        for _ in range(2):
            code, said, ran = self.sh(tools=[tool for tool in EVERY if tool != "brew"], SAGE_BREW=str(brew))
            self.assertEqual(code, 0, said)
            self.assertEqual(ran[-1], f"make -C {self.clone} install")
        self.assertEqual((self.home / ".zprofile").read_text().count(f"{brew} shellenv"), 1)

    def test_without_the_xcode_tools_it_prints_how_to_get_them_and_runs_nothing(self):
        code, said, ran = self.sh(FAKE_XCODE="2")
        self.assertNotEqual(code, 0)
        self.assertIn("xcode-select --install", said)
        self.assertEqual(ran, [])

    def test_too_little_free_disk_stops_it_before_anything_is_downloaded_and_says_how_much(self):
        code, said, ran = self.sh(FAKE_PYTHON_OLD="1", FAKE_FREE_KB=str(4 * GB // 1024))  # brew install would run
        self.assertNotEqual(code, 0)
        self.assertEqual(ran, [])
        self.assertIn("about 6 GB", said)
        self.assertIn("4 GB free", said)

    def test_less_than_16_gb_of_memory_is_said_once_and_the_install_goes_on(self):
        code, said, ran = self.sh(FAKE_MEMORY=str(8 * GB))
        self.assertEqual(code, 0, said)
        self.assertIn("16 GB", said)
        self.assertEqual(ran[-1], f"make -C {self.clone} install")
        self.assertNotIn("16 GB", self.sh()[1])  # a 16 GB Mac hears nothing about it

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
                self.assertTrue([step for step in ran if step.startswith(f"git -C {self.clone} fetch origin")], ran)
                self.assertEqual([step for step in ran if " clone " in step], [])
                self.assertEqual(ran[-1], f"make -C {self.clone} install")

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
        self.assertLessEqual(len(text.splitlines()), 70)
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


@unittest.skipUnless((ROOT / "Makefile").exists() and shutil.which("git") and shutil.which("make"),
                     "checks the source tree, with git and make")
class Update(unittest.TestCase):
    """A release's install.sh over an install that is there: it moves to that release, and loses nothing."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        top = Path(folder.name).resolve()
        self.home, self.bin, self.origin = top / "home", top / "bin", top / "1xabhay" / "sage-kernel"
        self.clone, self.file = self.home / "sage-kernel", top / "install.sh"
        for path in (self.home, self.bin, self.origin):
            path.mkdir(parents=True)
        for tool in EVERY:
            real = f'#!/bin/sh\nexec {shutil.which(tool)} "$@"\n' if tool in ("git", "make") else FAKE
            (self.bin / tool).write_text(real)
            (self.bin / tool).chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": str(self.bin), "FAKE_LOG": str(top / "log"), "FAKE_OS": "Darwin",
                    "FAKE_ARCH": "arm64", "FAKE_XCODE": "0", "FAKE_PYTHON_OLD": "0", "GIT_CONFIG_NOSYSTEM": "1", "SAGE_BREW": str(top / "no-brew"),
                    "FAKE_FREE_KB": str(100 * GB // 1024), "FAKE_MEMORY": str(16 * GB),
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        # The real Makefile's own guard, in front of an install that only says which release it is.
        guard = re.search(r"(?ms)^LINKED := .*?^MAIN_ONLY = [^\n]*\n", (ROOT / "Makefile").read_text()).group()
        self.git(self.origin, "init", "-q", "-b", "main")
        for tag in ("v1.2.1", "v1.2.2", "v1.2.3"):
            (self.origin / "Makefile").write_text(
                f"SHELL := /bin/bash\n{guard}install:\n\t$(MAIN_ONLY)\n\t@/bin/echo installed {tag}\n")
            (self.origin / ".gitignore").write_text(".env\n.backups/\nnotes\n")
            if tag == "v1.2.3":
                (self.origin / "notes").write_text("the release's")
            self.git(self.origin, "add", "-A", "-f")
            self.git(self.origin, "commit", "-q", "-m", tag)
            self.git(self.origin, "tag", "-a", tag, "-m", tag)

    def git(self, where, *args):
        return subprocess.run([shutil.which("git"), "-C", str(where), *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def installed(self, *how):
        """The install that is there: a clone of the older release, or as `how` says."""
        self.git(self.home, "clone", "-q", *(how or ("--branch", "v1.2.2")), f"file://{self.origin}", str(self.clone))

    def update(self, tag="v1.2.3"):
        stamped = subprocess.run([sys.executable, str(STAMP), tag], capture_output=True, text=True, check=True)
        self.file.write_text(stamped.stdout)
        done = subprocess.run(["/bin/sh", str(self.file)], env=self.env, cwd=self.home, check=False,
                              capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def assert_moved(self):
        code, said = self.update()
        self.assertEqual(code, 0, said)
        self.assertIn("\ninstalled v1.2.3\n", said)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.git(self.origin, "rev-parse", "v1.2.3^{commit}"))

    def assert_stopped(self, *words, tag="v1.2.3"):
        def state():
            return (self.git(self.clone, "rev-parse", "HEAD"), self.git(self.clone, "status", "--porcelain", "--branch"),
                    {f: f.read_bytes() for f in self.clone.iterdir() if f.is_file()})
        before = state()
        code, said = self.update(tag)
        self.assertNotEqual(code, 0, said)
        self.assertNotIn("\ninstalled", said)
        self.assertIn("install.sh: ", said)
        for word in (str(self.clone), *words):
            self.assertIn(word, said)
        self.assertEqual(state(), before)

    def test_an_older_release_moves_to_this_one_and_a_second_run_stays_there(self):
        self.installed()
        self.assert_moved()
        self.assert_moved()

    def test_a_shallow_clone_moves_too(self):
        self.installed("--depth", "1", "--branch", "v1.2.2")
        self.assert_moved()

    def test_settings_backups_and_stray_files_survive(self):
        self.installed()
        kept = [self.clone / name for name in (".env", ".backups/journal", ".DS_Store")]
        for file in kept:
            file.parent.mkdir(exist_ok=True)
            file.write_text("mine")
        self.assert_moved()
        self.assertEqual([file.read_text() for file in kept], ["mine"] * 3)

    def test_local_changes_stop_it(self):
        self.installed()
        (self.clone / ".gitignore").write_text(".env\n")
        self.assert_stopped("local changes")
        self.git(self.clone, "add", "-A")
        self.assert_stopped("local changes")

    def test_a_branch_with_its_own_commits_keeps_them(self):
        self.installed("--branch", "main")
        self.git(self.clone, "reset", "-q", "--hard", "v1.2.2")
        self.git(self.clone, "commit", "-q", "--allow-empty", "-m", "mine")
        mine = self.git(self.clone, "rev-parse", "main")
        self.assert_moved()
        self.assertEqual(self.git(self.clone, "rev-parse", "main"), mine)

    def test_commits_on_no_branch_stop_it(self):
        self.installed()
        self.git(self.clone, "commit", "-q", "--allow-empty", "-m", "mine")
        self.assert_stopped("no branch")

    def test_a_clone_newer_than_the_release_is_not_moved_back(self):
        # An older kernel cannot open the journal a newer one has written (docs/DEPLOYING.md).
        self.installed()
        self.assert_stopped("newer than v1.2.1", tag="v1.2.1")

    def test_a_file_the_release_would_overwrite_stops_it(self):
        self.installed()
        (self.clone / "notes").write_text("mine")  # ignored here, tracked in the release
        self.assert_stopped("v1.2.3")

    def test_a_release_that_cannot_be_fetched_stops_it(self):
        self.installed()
        self.assert_stopped("v9.9.9", tag="v9.9.9")


if __name__ == "__main__":
    unittest.main()
