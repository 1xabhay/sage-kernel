"""The docs stay honest: make/docs.py on a fixture, then on this checkout."""

import importlib.util
import re
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "make" / "docs.py"
INSTALL = ("curl -fsSLO https://github.com/1xabhay/sage-kernel/releases/latest/download/install.sh "
           "&& sh install.sh")
CLONE = "git clone https://github.com/1xabhay/sage-kernel ~/sage-kernel"
FIRST_SCREEN = (
    ("Sage is a pet that lives on your Mac: it listens, talks back and remembers you, and nothing you say "
     "leaves the machine."),
    INSTALL,
    CLONE,
    "sh ~/sage-kernel/install.sh",
    "**Requirements:** an Apple Silicon Mac",
    "**English only.**",
    "no telemetry",
    "(docs/START.md)",
    "](https://github.com/1xabhay/sage-kernel/issues)",
)


@unittest.skipUnless(SCRIPT.exists() and (ROOT / ".git").exists() and shutil.which("git") and shutil.which("make"),
                     "checks the source tree; the image ships without it")
class DocsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("docs", SCRIPT)
        cls.docs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.docs)

    def test_the_checker_finds_dead_links_and_unknown_targets_in_a_fixture(self):
        self.docs.selftest()

    def test_every_link_and_make_command_in_this_checkout_resolves(self):
        self.assertEqual(self.docs.check(), [])

    def test_the_readmes_first_screen_says_what_sage_is_how_to_try_it_and_what_it_needs(self):
        first = "\n".join((ROOT / "README.md").read_text().splitlines()[:25])
        for piece in FIRST_SCREEN:
            with self.subTest(piece):
                self.assertIn(piece, first)

    def test_the_one_line_install_is_a_line_of_its_own_before_the_clone_instructions(self):
        lines = (ROOT / "README.md").read_text().splitlines()
        self.assertIn(INSTALL, lines)
        self.assertLess(lines.index(INSTALL), lines.index(CLONE))

    def test_the_language_is_said_before_anything_is_downloaded(self):
        # Both speech models are English ones (devices/reachy-mini/apps/reachy_sage_voice/services).
        readme = (ROOT / "README.md").read_text()
        self.assertLess(readme.index("**English only.**"), readme.index(INSTALL))
        guide = (ROOT / "docs" / "START.md").read_text()
        before = guide[guide.index("## Before you start"):guide.index("## Install")]
        self.assertIn("**English only.**", before)

    def test_no_readme_line_pipes_curl_into_a_shell(self):
        # The one-line install saves the script first, so a person can read it before it runs.
        for line in (ROOT / "README.md").read_text().splitlines():
            self.assertIsNone(re.search(r"\bcurl\b.*\|\s*(sudo\s+)?(ba|z)?sh\b", line), line)

    def test_the_first_day_guide_covers_talking_restarting_the_mac_and_removing(self):
        # Without Docker sage-up works with no robot too (tests/test_native.py); a Sage in Docker with no robot still
        # needs colima start, and the guide says so.
        guide = (ROOT / "docs" / "START.md").read_text()
        for piece in ("make -C ~/sage-kernel/devices/reachy-mini/apps/reachy_sage_voice talk", "colima start",
                      "make -C ~/sage-kernel sage-down", "make -C ~/sage-kernel sage-up",
                      "make -C ~/sage-kernel uninstall", "/issues/104"):
            with self.subTest(piece):
                self.assertIn(piece, guide)


if __name__ == "__main__":
    unittest.main()
