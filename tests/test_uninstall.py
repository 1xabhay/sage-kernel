"""make uninstall: what make install made is gone, what the person told Sage is not.

Host-only (make source): the image ships without make/. Nothing here touches Docker, launchd or Ollama: every
command goes to a fake runner that records it and answers from a table, and the home is a temporary folder.
"""

import contextlib
import io
import plistlib
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import uninstall
    import updown

VOICE = "devices/reachy-mini/apps/reachy_sage_voice"
JOURNAL, VOICEPRINT = "sage-kernel_kernel-data", "reachy-sage-voice-profiles"
FORBIDDEN = re.compile(r"down -v|volume rm|rm -rf|prune|colima delete|--volumes|\brm (-\w+ )*-\w*v")
OTHERS = {"postgres", "sage-kernel-test-main-conformance-1"}  # not Sage's live containers: never touched


class Mac:
    """A Mac with Sage on it, as the uninstaller sees it: what runs, what is loaded, everything that was run."""

    def __init__(self, containers=(), running=(), loaded=(), docker=True, fails=(), stuck=()):
        self.containers, self.running, self.loaded = set(containers) | OTHERS, set(running), set(loaded)
        self.docker, self.fails, self.stuck, self.ran = docker, fails, set(stuck), []

    def __call__(self, command, check=True):
        line = " ".join(command)
        self.ran.append(line)
        code, out, name = 0, "", command[-1]
        if any(piece in line for piece in self.fails) or (command[0] == "docker" and not self.docker):
            code = 1
        elif command[0] == "docker" and "ps" in command:
            out = "\n".join(sorted(self.containers))
        elif command[0] == "docker" and "volume" in command:
            out = f"{JOURNAL}\n{VOICEPRINT}\nsomeone-elses"
        elif "inspect" in command:
            code, out = (0, "true" if name in self.running else "false") if name in self.containers else (1, "")
        elif command[0] == "docker" and "stop" in command:
            self.running.discard(name)
        elif command[0] == "docker" and "rm" in command:
            code = 1 if name in self.running else 0  # as Docker: a running container is not removed
            self.containers -= set() if code else {name}
        elif line.startswith("launchctl print "):
            code = 0 if name.rsplit("/", 1)[-1] in self.loaded else 113
        elif line.startswith("launchctl bootout "):
            job = name.rsplit("/", 1)[-1]
            code = 0 if job in self.loaded else 3
            self.loaded -= {job} - self.stuck
        if check and code:
            raise SystemExit(f"{line}: failed")
        return SimpleNamespace(returncode=code, stdout=out)

    def index(self, piece):
        return next(i for i, line in enumerate(self.ran) if piece in line)


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class Uninstall(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.home = Path(folder.name) / "sage-kernel", Path(folder.name) / "home"
        self.agents = self.home / "Library" / "LaunchAgents"
        self.settings = self.home / "Library" / "Application Support" / "reachy_mini" / "sage_voice" / ".env"
        self.copy = self.root / ".backups" / "journal-1.sqlite3"
        self.kept = [self.root / ".env", self.settings, self.copy]
        for file in self.kept:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("SAGE_MODEL=a-model:4b\n")
        self.agents.mkdir(parents=True)
        self.other = self.agents / "com.someone.else.plist"
        self.other.write_text("")

    def mac(self, robot=True, **more):
        """A Mac after make install: with no robot there is no voice job and no login job."""
        jobs = set(uninstall.JOBS) if robot else {"ai.sage.reachy-pocket"}
        for job in jobs:
            (self.agents / f"{job}.plist").write_text("")
        sage = {updown.KERNEL, *updown.SERVICES}
        return Mac(**{"containers": sage, "running": sage, "loaded": jobs, **more})

    def uninstall(self, mac):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            uninstall.uninstall(mac, self.root, self.agents, self.settings, "501", wait=lambda s: None)
        return said.getvalue()

    def plists(self):
        return {file.name for file in self.agents.iterdir()}

    def test_with_and_without_a_robot_every_job_and_container_goes_and_nothing_of_anyone_else_s(self):
        for robot in (True, False):
            with self.subTest(robot=robot):
                mac = self.mac(robot)
                self.uninstall(mac)
                self.assertEqual((mac.containers, mac.running, mac.loaded), (OTHERS, set(), set()))
                self.assertEqual(self.plists(), {self.other.name})

    def test_no_command_it_runs_can_delete_the_memory(self):
        for mac in (self.mac(), self.mac(robot=False), self.mac(running=()), self.mac(docker=False)):
            with contextlib.suppress(SystemExit):
                self.uninstall(mac)
            self.assertTrue(mac.ran)
            for line in mac.ran:
                self.assertNotRegex(line, FORBIDDEN)
        for file in self.kept:
            self.assertTrue(file.exists(), file)

    def test_the_forbidden_words_are_found_when_they_are_there(self):
        for line in ("docker compose down -v", f"docker volume rm {JOURNAL}", "rm -rf x", "docker system prune",
                     "colima delete", "docker rm -v x", "docker rm -fv x"):
            self.assertRegex(line, FORBIDDEN)

    def test_a_running_kernel_is_backed_up_before_anything_is_touched(self):
        mac = self.mac()
        self.uninstall(mac)
        for piece in ("launchctl bootout", " stop ", " rm "):
            self.assertLess(mac.index("make backup"), mac.index(piece))

    def test_a_backup_that_fails_stops_it_with_everything_still_in_place(self):
        mac = self.mac(fails=("make backup",))
        before = (set(mac.containers), set(mac.running), set(mac.loaded), self.plists())
        with self.assertRaisesRegex(SystemExit, "backup failed.*nothing was removed"):
            self.uninstall(mac)
        self.assertEqual((mac.containers, mac.running, mac.loaded, self.plists()), before)

    def test_a_kernel_that_is_stopped_cannot_be_copied_and_its_volume_is_still_kept(self):
        mac = self.mac(running=())
        said = self.uninstall(mac)
        self.assertNotIn("make backup", mac.ran)
        self.assertEqual(mac.containers, OTHERS)
        self.assertIn(JOURNAL, said)

    def test_the_jobs_stop_before_the_containers_and_the_voice_before_the_tts_it_speaks_through(self):
        mac = self.mac()
        self.uninstall(mac)
        order = [mac.index(f"bootout gui/501/{job}") for job in ("ai.sage.up", "ai.sage.reachy-voice", "ai.sage.reachy-pocket")]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], mac.index(" stop "))

    def test_a_job_that_does_not_unload_stops_it_and_keeps_its_plist(self):
        mac = self.mac(stuck={"ai.sage.reachy-voice"})
        with self.assertRaisesRegex(SystemExit, "ai.sage.reachy-voice did not unload"):
            self.uninstall(mac)
        self.assertIn("ai.sage.reachy-voice.plist", self.plists())
        self.assertEqual(mac.containers, {updown.KERNEL, *updown.SERVICES} | OTHERS)

    def test_with_no_docker_answering_the_jobs_go_and_it_says_the_containers_are_still_there(self):
        mac = self.mac(docker=False)
        with self.assertRaisesRegex(SystemExit, "(?s)Docker does not answer.*containers.*make uninstall again"):
            self.uninstall(mac)
        self.assertEqual((mac.loaded, self.plists()), (set(), {self.other.name}))

    def test_a_second_run_finds_nothing_to_remove_and_says_the_same(self):
        mac = self.mac()
        first = self.uninstall(mac)
        mac.ran.clear()
        self.assertEqual(self.uninstall(mac), first)
        self.assertFalse([line for line in mac.ran if " stop " in line and "docker" in line or " rm " in line])

    def test_it_ends_with_what_was_kept_where_and_the_command_that_removes_each(self):
        said = self.uninstall(self.mac())
        for piece in (f"volume rm {JOURNAL}", f"volume rm {VOICEPRINT}", f"rm -rf {shlex.quote(str(self.root / '.backups'))}",
                      f"rm {shlex.quote(str(self.root / '.env'))}", f"rm {shlex.quote(str(self.settings))}",
                      f"rm -rf {shlex.quote(str(self.root))}", "ollama rm a-model:4b", "Homebrew", "colima"):
            self.assertIn(piece, said)
        self.assertNotIn("someone-elses", said)

    def test_it_does_not_say_it_kept_what_is_not_there(self):
        self.settings.unlink()
        self.copy.unlink()
        self.copy.parent.rmdir()
        said = self.uninstall(self.mac())
        self.assertNotIn(str(self.settings), said)
        self.assertNotIn(str(self.copy.parent), said)

    def test_it_knows_every_launchd_job_and_every_live_container_this_repository_makes(self):
        makefiles = [ROOT / "Makefile", ROOT / VOICE / "Makefile", ROOT / VOICE / "services" / "Makefile"]
        labels = {label for file in makefiles for label in re.findall(r"(?m)^\w*LABEL \??:?= *(ai\.sage\.\S+)", file.read_text())}
        self.assertEqual(set(uninstall.JOBS), labels)
        made = set()
        for file in (ROOT / "compose.yaml", ROOT / VOICE / "services" / "compose.yaml"):
            text = file.read_text()
            project = re.search(r"(?m)^name: (\S+)", text)[1]
            services = re.search(r"(?ms)^services:\n(.*?)^(?=\w)", text)[1]
            made |= {f"{project}-{name}-1" for name in re.findall(r"(?m)^  ([\w-]+):$", services)}
        self.assertEqual(set(uninstall.CONTAINERS), made)

    def test_the_makefile_runs_it_only_from_the_main_checkout(self):
        self.assertRegex((ROOT / "Makefile").read_text(),
                         r"(?m)^uninstall:\n\t\$\(MAIN_ONLY\)\n\t@?\$\(PYTHON\) make/uninstall\.py$")

    def test_only_our_sage_app_is_removed_from_applications(self):
        for ident, gone in (("ai.sage.app", True), ("local.sage.talk", False)):
            with self.subTest(ident=ident):
                app = self.home / "Applications" / "Sage.app"
                (app / "Contents").mkdir(parents=True, exist_ok=True)
                (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": ident}))
                with contextlib.redirect_stdout(io.StringIO()):
                    uninstall.remove_app(self.home / "Applications")
                self.assertEqual(app.exists(), not gone)
        uninstall.remove_app(self.home / "Nowhere")  # no app: nothing to do


if __name__ == "__main__":
    unittest.main()
