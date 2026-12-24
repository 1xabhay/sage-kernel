"""bin/sage: one word per thing a person does, each forwarded to the make target that does it today.

Host-only (make source): the image ships without bin/ and make/. A fake make and curl early on PATH record
their argv; nothing here touches the live install, Homebrew's bin or a running service.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAGE = ROOT / "bin" / "sage"
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import install
    import uninstall

VOICE = "devices/reachy-mini/apps/reachy_sage_voice"
VERBS = ("talk", "memory", "status", "start", "stop", "upgrade", "version", "uninstall", "help")
# Each fake writes one line per call: its name, then its arguments separated by a unit separator.
FAKE = """#!/bin/sh
{ printf '%s' "$(basename "$0")"; for a; do printf '\\037%s' "$a"; done; echo; } >> "$SAGE_TEST_LOG"
if [ "$(basename "$0")" = curl ]; then
    while [ $# -gt 0 ]; do [ "$1" = -o ] && printf 'echo installer-ran "$@"\\n' > "$2"; shift; done
    printf 401
fi
"""


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without bin/")
class Cli(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir, fakes = Path(folder.name) / "sage-kernel", Path(folder.name) / "fakes"
        self.dir.mkdir()
        fakes.mkdir()
        (self.dir / "pyproject.toml").write_text('[project]\nname = "sage-kernel"\nversion = "9.8.7"\n')
        for name in ("make", "curl"):
            (fakes / name).write_text(FAKE)
            (fakes / name).chmod(0o755)
        self.log = Path(folder.name) / "argv"
        self.env = {**os.environ, "SAGE_DIR": str(self.dir), "SAGE_TEST_LOG": str(self.log),
                    "PATH": f"{fakes}{os.pathsep}{os.environ['PATH']}"}

    def sage(self, *args):
        return subprocess.run(["sh", str(SAGE), *args], env=self.env, capture_output=True, text=True, timeout=30, check=False)

    def calls(self):
        return [line.split("\x1f") for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_each_verb_forwards_to_the_target_that_does_it(self):
        d = str(self.dir)
        for verb, call in (("talk", ["make", "-C", f"{d}/{VOICE}", "talk"]),
                           ("memory", ["make", "-C", d, "memory", "ARGS="]),
                           ("start", ["make", "-C", d, "sage-up"]),
                           ("stop", ["make", "-C", d, "sage-down"]),
                           ("uninstall", ["make", "-C", d, "uninstall"])):
            with self.subTest(verb):
                self.log.unlink(missing_ok=True)
                done = self.sage(verb)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.calls(), [call])

    def test_memory_arguments_reach_the_kernel_as_the_person_typed_them(self):
        done = self.sage("edit", "3")  # not a verb
        self.assertEqual(done.returncode, 2)
        self.sage("memory", "edit", "3", "it's my $HOME, two  spaces")
        (call,) = self.calls()
        self.assertEqual(call[:4], ["make", "-C", str(self.dir), "memory"])
        # make expands $$ to $, then its shell splits the words: run that same shell on what make would hand it.
        args = call[4].removeprefix("ARGS=").replace("$$", "$")
        words = subprocess.run(["sh", "-c", f'for a in {args}; do printf "%s\\n" "$a"; done'],
                               capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(words, ["edit", "3", "it's my $HOME, two  spaces"])

    def test_status_asks_the_kernel_s_health_and_a_401_is_up(self):
        done = self.sage("status")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("up", done.stdout)
        (call,) = self.calls()
        self.assertEqual(call[0], "curl")
        self.assertIn("127.0.0.1:8776/v1/health", " ".join(call))

    def test_upgrade_runs_the_latest_release_s_installer_with_sh(self):
        done = self.sage("upgrade")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("installer-ran", done.stdout)
        self.assertIn("memory", done.stdout)  # it says the memory is kept
        (call,) = self.calls()
        self.assertIn("https://github.com/1xabhay/sage-kernel/releases/latest/download/install.sh", call)
        self.assertIn("-fsSL", call)

    def test_version_is_the_project_s_and_the_commit_s(self):
        done = self.sage("version")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("9.8.7", done.stdout)

    def test_help_and_no_arguments_list_every_verb(self):
        for args in ((), ("help",)):
            done = self.sage(*args)
            self.assertEqual(done.returncode, 0)
            for verb in VERBS:
                self.assertIn(verb, done.stdout)
        self.assertEqual(self.calls(), [])

    def test_an_unknown_verb_prints_the_usage_on_stderr_and_exits_2(self):
        done = self.sage("dance")
        self.assertEqual(done.returncode, 2)
        self.assertIn("talk", done.stderr)
        self.assertEqual(done.stdout, "")


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class Link(unittest.TestCase):
    """make install puts `sage` on PATH, never over another program's sage (SageMath); uninstall takes back only its own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bin, self.script = Path(folder.name) / "bin", Path(folder.name) / "repo" / "bin" / "sage"
        self.bin.mkdir()
        self.script.parent.mkdir(parents=True)
        self.script.write_text("#!/bin/sh\n")

    def test_a_free_name_is_linked_and_a_second_run_changes_nothing(self):
        for _ in range(2):
            self.assertEqual(install.link(self.script, self.bin, which=lambda _: None), "sage")
            self.assertEqual((self.bin / "sage").resolve(), self.script.resolve())
        self.assertFalse((self.bin / "sagek").exists())

    def test_another_sage_in_the_bin_is_kept_and_this_one_is_sagek(self):
        (self.bin / "sage").write_text("#!/bin/sh\necho sagemath\n")
        self.assertEqual(install.link(self.script, self.bin, which=lambda _: None), "sagek")
        self.assertEqual((self.bin / "sage").read_text(), "#!/bin/sh\necho sagemath\n")
        self.assertEqual((self.bin / "sagek").resolve(), self.script.resolve())

    def test_another_sage_elsewhere_on_path_is_not_shadowed(self):
        other = self.bin.parent / "sagemath"
        other.write_text("")
        name = install.link(self.script, self.bin, which=lambda n: str(other) if n == "sage" else None)
        self.assertEqual(name, "sagek")
        self.assertFalse((self.bin / "sage").exists())

    def test_with_both_names_taken_nothing_is_linked_and_the_full_path_is_the_command(self):
        for name in ("sage", "sagek"):
            (self.bin / name).write_text("")
        self.assertEqual(install.link(self.script, self.bin, which=lambda _: None), str(self.script))

    def test_uninstall_removes_its_own_links_and_leaves_another_sage(self):
        (self.bin / "sage").write_text("sagemath")
        (self.bin / "sagek").symlink_to(self.script)
        uninstall.unlink(self.script, self.bin)
        self.assertEqual((self.bin / "sage").read_text(), "sagemath")
        self.assertFalse(os.path.lexists(self.bin / "sagek"))
        other = self.bin.parent / "elsewhere"
        other.write_text("")
        (self.bin / "sagek").symlink_to(other)  # a link, but not to this repository's
        uninstall.unlink(self.script, self.bin)
        self.assertTrue((self.bin / "sagek").is_symlink())


if __name__ == "__main__":
    unittest.main()
