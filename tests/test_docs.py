"""The docs stay honest: make/docs.py on a fixture, then on this checkout."""

import importlib.util
import re
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "make" / "docs.py"
FIRST_SCREEN = (
    ("Sage is a pet that lives on your Mac: it listens, talks back and remembers you, and nothing you say "
     "leaves the machine."),
    "git clone https://github.com/1xabhay/sage-kernel ~/sage-kernel",
    "sh ~/sage-kernel/install.sh",
    "**Requirements:** an Apple Silicon Mac",
    "no telemetry",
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

    def test_no_readme_line_pipes_curl_into_a_shell_while_there_is_no_release(self):
        # Until a release carries install.sh, such a line would fetch nothing (404). When one does, allow
        # the release's own URL here, and only that.
        for line in (ROOT / "README.md").read_text().splitlines():
            self.assertIsNone(re.search(r"\bcurl\b.*\|\s*(sudo\s+)?(ba|z)?sh\b", line), line)

    def test_the_first_day_guide_covers_talking_restarting_the_mac_and_removing(self):
        # With no robot make sage-up refuses (the voice's job was never installed), so the guide must not send
        # a newcomer there.
        guide = (ROOT / "docs" / "START.md").read_text()
        for piece in ("make -C ~/sage-kernel/devices/reachy-mini/apps/reachy_sage_voice talk", "colima start",
                      "make -C ~/sage-kernel uninstall", "/issues/104"):
            with self.subTest(piece):
                self.assertIn(piece, guide)
        self.assertNotIn("sage-up", guide)


if __name__ == "__main__":
    unittest.main()
