"""make nightly and the ai.sage.nightly agent: the speech-model tests, run while the pet is stopped.

Host-only (make source): the image ships without make/. Nothing here touches Docker, launchd or a
model: every command goes to test_updown's fake Mac, and the bot's log and the clock are given.
"""

import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "make" / "nightly.plist.in"
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import nightly
    import updown

    from tests.test_updown import Machine

TURN = "2026-11-08 %s,007 499866.1 reachy-x INFO:reachy_sage_voice.sage:turn start (kernel lane): voice ended"
STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ "


def suites(target: str) -> set[str]:
    """The folders whose tests the services' make target runs."""
    makefile = (nightly.SERVICES / "Makefile").read_text()
    body = re.search(rf"^{target}:.*\n((?:\t.*\n?)*)", makefile, re.MULTILINE).group(1)
    return set(re.findall(r"discover -s (\S+)", body))


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class LaneTests(unittest.TestCase):
    def test_every_services_suite_is_in_the_gate_or_in_the_nightly_lane(self):
        # A suite in neither lane is run by nothing, and fails unnoticed (the TTS timing test, 2026-12-10).
        have = {path.parent.name for path in nightly.SERVICES.glob("*/test_*.py")}
        self.assertEqual(have - suites("test-research") - suites("test-models"), set())
        self.assertLessEqual({"stt", "tts"}, suites("test-models"))  # they load the speech models
        self.assertRegex((nightly.SERVICES / "Makefile").read_text(), r"(?m)^test: test-research test-align$")  # neither loads a model

    def test_the_agent_runs_the_whole_models_target_so_a_suite_added_to_it_is_covered(self):
        self.assertEqual(nightly.TESTS, ["make", "-C", str(nightly.SERVICES), "test-models"])
        self.assertIn("make nightly", TEMPLATE.read_text())
        self.assertRegex((ROOT / "Makefile").read_text(), r"(?m)^nightly:\n\t\$\(MAIN_ONLY\)\n.*make/nightly\.py")


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class NightTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.agents = Path(folder.name)
        for job in updown.JOBS:
            (self.agents / f"{job}.plist").write_text("")
        self.log = self.agents / "logs" / "nightly.log"
        self.everything = {updown.KERNEL, *updown.SERVICES}
        self.machine = Machine(running=self.everything, loaded=updown.JOBS)

    def night(self, run=None, lines=list, now=lambda: 0.0):
        return nightly.night(run or self.machine, self.agents, "501", self.log, lines=lines, now=now,
                             sleep=lambda s: None)

    def answering(self, answer):
        """The fake Mac, with `make test-models` answered by ``answer`` (called while Sage is down)."""
        def run(command, check=True):
            if command[-1] == "test-models":
                self.machine.ran.append(" ".join(command))
                self.assertEqual((self.machine.running, self.machine.loaded), (set(), set()))  # never beside the pet
                return answer()
            return self.machine(command, check)
        return run

    def assert_up(self):
        self.assertEqual((self.machine.running, self.machine.loaded), (self.everything, set(updown.JOBS)))

    def test_a_quiet_night_stops_sage_runs_the_tests_starts_it_again_and_logs_pass(self):
        code = self.night(self.answering(lambda: SimpleNamespace(returncode=0, stdout="", stderr="")))
        ran = self.machine
        self.assertIn(" ".join(nightly.TESTS), ran.ran)
        self.assertLess(ran.index("launchctl bootout"), ran.index("test-models"))
        self.assertLess(ran.index("test-models"), ran.index("launchctl bootstrap"))
        self.assert_up()
        self.assertEqual(code, 0)
        self.assertRegex(self.log.read_text(), STAMP + r"pass \(\d+ s\)\n$")

    def test_a_failing_suite_still_starts_sage_again_and_the_log_names_it(self):
        echoed = "uv run python -m unittest discover -s stt -t stt\nuv run python -m unittest discover -s tts -t tts\n"
        code = self.night(self.answering(lambda: SimpleNamespace(returncode=2, stdout=echoed, stderr="FAILED")))
        self.assert_up()
        self.assertEqual(code, 1)
        self.assertRegex(self.log.read_text(), STAMP + r"fail tts \(\d+ s\)\n$")  # make stops at the first to fail

    def test_tests_that_raise_never_leave_sage_down(self):
        def interrupted():
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.night(self.answering(interrupted))
        self.assert_up()
        self.assertRegex(self.log.read_text(), STAMP + r"fail did not finish")

    def test_a_stop_that_fails_half_way_never_leaves_sage_down(self):
        def run(command, check=True):
            if command[:2] == ["launchctl", "bootout"] and command[-1].endswith(updown.JOBS[0]):
                self.machine(command, check)
                raise SystemExit("launchctl bootout: failed")
            return self.machine(command, check)
        with self.assertRaises(SystemExit):
            self.night(run)
        self.assert_up()
        self.assertFalse([line for line in self.machine.ran if "test-models" in line])
        self.assertIn("fail did not finish", self.log.read_text())

    def test_the_owner_speaking_during_the_wait_skips_the_night_and_sage_is_never_stopped(self):
        base = nightly.live_models.stamp("2026-11-08 04:45:00")
        slept = []
        code = nightly.night(self.machine, self.agents, "501", self.log, lines=lambda: [TURN % "04:45:10"],
                             now=lambda: base, sleep=slept.append)
        self.assertEqual(self.machine.ran, [f"launchctl print gui/501/{updown.JOBS[-1]}"])  # read-only
        self.assertEqual((code, slept), (0, []))
        self.assertRegex(self.log.read_text(), STAMP + r"skipped the owner spoke")

    def test_a_wait_for_quiet_ends_and_the_night_is_skipped(self):
        base = nightly.live_models.stamp("2026-11-08 04:45:00")  # a clock that stands still: never quiet
        slept = []
        nightly.night(self.machine, self.agents, "501", self.log, lines=lambda: [TURN % "04:40:00"],
                      now=lambda: base, sleep=slept.append)
        self.assertLess(sum(slept), 3600)
        self.assertFalse([line for line in self.machine.ran if "launchctl print" not in line])
        self.assertIn("skipped not quiet", self.log.read_text())

    def test_a_turn_a_while_before_the_night_is_waited_out(self):
        clock = iter(range(0, 10**6, 60))
        base = nightly.live_models.stamp("2026-11-08 04:45:00")
        self.night(lines=lambda: [TURN % "04:40:00"], now=lambda: base + next(clock))
        self.assertIn("test-models", " ".join(self.machine.ran))
        self.assert_up()

    def test_a_sage_the_owner_shut_down_is_left_down(self):
        self.machine = Machine()
        self.night()
        self.assertFalse([line for line in self.machine.ran if "bootstrap" in line or "docker" in line])
        self.assertIn("skipped Sage is down", self.log.read_text())

    def test_tests_that_never_end_are_stopped_with_all_they_started(self):
        done = nightly._run([sys.executable, "-c", "import time; print('discover -s stt', flush=True); time.sleep(60)"],
                            check=False, timeout=1)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no end", done.stderr)


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class NightlyAgentTests(unittest.TestCase):
    def test_the_template_runs_after_the_upkeep_job_and_names_no_home(self):
        text = TEMPLATE.read_text()
        self.assertNotRegex(text, r"/Users/|/home/")
        job, upkeep = plistlib.loads(text.encode()), plistlib.loads((ROOT / "make" / "maintain.plist.in").read_bytes())
        when = lambda plist: (plist["StartCalendarInterval"]["Hour"], plist["StartCalendarInterval"]["Minute"])
        self.assertGreater(when(job), when(upkeep))  # the backup and its drill first, with the kernel up
        self.assertNotIn("KeepAlive", job)
        self.assertNotIn("RunAtLoad", job)
        self.assertGreaterEqual(job["ExitTimeOut"], updown.HEALTHY_WITHIN_S)  # time to start Sage again when stopped

    def test_nightly_plist_renders_every_placeholder_and_finds_uv(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, tools = Path(tmp) / "nightly.plist", Path(tmp) / "tools"
            tools.mkdir()
            (tools / "uv").write_text("#!/bin/sh\n")
            (tools / "uv").chmod(0o755)
            done = subprocess.run(["make", "-s", "nightly-plist", f"NIGHTLY_PLIST={out}"], check=False, cwd=ROOT,
                                  capture_output=True, text=True, timeout=30,
                                  env={**os.environ, "HOME": tmp, "PATH": f"{tools}:{os.environ['PATH']}"})
            self.assertEqual(done.returncode, 0, done.stderr)
            plist = plistlib.loads(out.read_bytes())
            if shutil.which("plutil"):
                self.assertEqual(subprocess.run(["plutil", "-lint", "-s", str(out)], check=False).returncode, 0)
        self.assertEqual(plist["Label"], "ai.sage.nightly")
        self.assertTrue(Path(plist["WorkingDirectory"], "Makefile").exists())
        self.assertNotIn("@", out.name + str(plist))
        # launchd's PATH has no uv on it, and make test-models runs uv.
        self.assertEqual(plist["EnvironmentVariables"]["PATH"].split(":")[0], str(tools))
        self.assertEqual(plist["StandardOutPath"], f"{tmp}/Library/Logs/reachy-sage/nightly.out")

    def test_nightly_on_and_off_load_and_unload_only_the_nightly_agent(self):
        make = (ROOT / "Makefile").read_text()
        for target in ("nightly-on", "nightly-off"):
            body = re.search(rf"^{target}:.*\n((?:\t.*\n?)*)", make, re.MULTILINE).group(1)
            self.assertIn("$(NIGHTLY_LABEL)" if target == "nightly-off" else "$(NIGHTLY_PLIST)", body)
            self.assertNotRegex(body, r"reachy-voice|reachy-pocket|MAINTAIN")


if __name__ == "__main__":
    unittest.main()
