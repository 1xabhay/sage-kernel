"""Sage.app (app/mac): its Info.plist and its build, with the Xcode command line tools only.

Mac only (make source, and the mac-app workflow): skipped elsewhere, so the Linux image stays green. The app is
built into a temporary folder and never started: starting it would start the voice and open the microphone.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "mac"


def plist(key: str) -> str:
    return subprocess.run(["plutil", "-extract", key, "raw", "-o", "-", str(APP / "Info.plist")],
                          capture_output=True, text=True, check=True).stdout.strip()


@unittest.skipUnless(sys.platform == "darwin", "builds a Mac app: macOS only")
class MacAppTests(unittest.TestCase):
    def test_the_plist_is_valid_names_the_app_and_says_why_it_needs_the_microphone(self):
        subprocess.run(["plutil", "-lint", str(APP / "Info.plist")], check=True, capture_output=True)
        self.assertEqual(plist("CFBundleIdentifier"), "ai.sage.app")
        self.assertEqual(plist("CFBundleExecutable"), "Sage")
        self.assertIn("microphone", plist("NSMicrophoneUsageDescription").lower())

    def test_the_build_script_makes_a_signed_executable_app(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run(["sh", str(APP / "build.sh"), out], check=True, capture_output=True, timeout=600)
            app = Path(out) / "Sage.app"
            self.assertTrue(os.access(app / "Contents" / "MacOS" / "Sage", os.X_OK))
            self.assertEqual((app / "Contents" / "Info.plist").read_bytes(), (APP / "Info.plist").read_bytes())
            subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True, capture_output=True)
            shown = subprocess.run(["codesign", "-dv", str(app)], capture_output=True, text=True, check=True).stderr
            self.assertRegex(shown, r"flags=\S*\(adhoc,runtime\)")  # the hardened runtime
            entitled = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(app)],
                                      capture_output=True, text=True, check=True).stdout
            self.assertIn("com.apple.security.device.audio-input", entitled)  # the microphone, under it

    def test_the_environment_chooses_nothing_and_the_page_address_is_not_logged(self):
        # SelfTest.swift checks the pure parts: a hostile SAGE_DIR, MAKEFLAGS, PYTHONPATH, DYLD_* or HOME never
        # reaches the child or moves the folder, and the line with the page address is not passed on.
        with tempfile.TemporaryDirectory() as out:
            subprocess.run(["swiftc", "-D", "SELFTEST", "-parse-as-library", "-o", f"{out}/selftest",
                            str(APP / "Sage.swift"), str(APP / "SelfTest.swift")], check=True, timeout=600)
            ran = subprocess.run([f"{out}/selftest"], check=False, capture_output=True, text=True, timeout=60)
            self.assertEqual((ran.returncode, ran.stdout.splitlines()[-1:]), (0, ["ok"]), ran.stdout)
            self.assertNotIn("s3cr3t", ran.stdout)  # it starts a stand-in voice, whose other lines are passed on


if __name__ == "__main__":
    unittest.main()
