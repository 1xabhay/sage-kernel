"""make install ROBOT=<host>: from a fresh clone to a talking robot, in one command.

Host-only (make source): the image ships without make/. Nothing here touches Docker, launchd, Ollama
or a robot: every command goes to a fake runner that records it and answers from a table.
"""

import contextlib
import io
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import install

TOOLS = {"docker", "uv", "ollama", "colima", "brew"}
ORDER = ("curl", "colima info", "ollama pull qwen3:4b-instruct", "daemon/start?wake_up=false",
         "start sage-kernel-kernel-1", "make up", "services deploy SHA=HEAD",
         "services pocket-on", "reachy_sage_voice deploy", "make sage-up")


class Mac:
    """A Mac as the installer sees it: the tools it has, what fails, and everything that was run."""

    def __init__(self, tools=TOOLS, fails=()):
        self.tools, self.fails, self.ran = set(tools), fails, []

    def which(self, tool):
        return f"/opt/homebrew/bin/{tool}" if tool in self.tools else None

    def __call__(self, command, check=True):
        line = " ".join(command)
        self.ran.append(line)
        code = 1 if any(piece in line for piece in self.fails) else 0
        if check and code:
            raise SystemExit(f"{line}: failed")
        return SimpleNamespace(returncode=code)

    def index(self, piece):
        return next(i for i, line in enumerate(self.ran) if piece in line)


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class Install(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.settings = Path(folder.name) / "sage-kernel", Path(folder.name) / "home" / "sage_voice" / ".env"
        voice = self.root / install.VOICE
        voice.mkdir(parents=True)
        (self.root / ".env.example").write_text(
            "SAGE_DEVICES=reachy=replace-with-a-32-plus-character-token\nSAGE_MODEL=qwen3:4b-instruct\nSAGE_TZ=\n")
        (voice / ".env.example").write_text("SAGE_VOICE_KERNEL_URL=http://127.0.0.1:8776\nSAGE_VOICE_KERNEL_TOKEN=\n")

    def install(self, mac, robot="reachy-mini.local", **more):
        with contextlib.redirect_stdout(io.StringIO()):  # each step is printed as it starts
            install.install(mac, self.root, self.settings, robot, which=mac.which, zone="Europe/Paris", **more)

    def read(self, file):
        return dict(line.split("=", 1) for line in file.read_text().splitlines() if "=" in line)

    def test_a_fresh_mac_goes_from_the_clone_to_sage_up_each_step_after_the_one_it_needs(self):
        mac = Mac()
        self.install(mac)
        places = [mac.index(piece) for piece in ORDER]
        self.assertEqual(places, sorted(places), mac.ran)
        self.assertNotIn("colima start --cpu", " ".join(mac.ran))  # Docker answered

    def test_the_kernel_and_the_voice_get_one_new_token_and_the_voice_the_robot(self):
        self.install(Mac())
        kernel, voice = self.read(self.root / ".env"), self.read(self.settings)
        name, token = kernel["SAGE_DEVICES"].split("=")
        self.assertEqual(name, "reachy")
        self.assertGreaterEqual(len(token), 32)
        self.assertNotIn("replace", token)
        self.assertEqual(kernel["SAGE_TZ"], "Europe/Paris")
        self.assertEqual(voice["SAGE_VOICE_KERNEL_TOKEN"], token)
        self.assertEqual(voice["REACHY_MINI_HOST"], "reachy-mini.local")
        for file in (self.root / ".env", self.settings):
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600, file)

    def test_settings_that_are_there_are_kept_and_a_second_run_changes_nothing(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=lamp={'l' * 40},reachy={'r' * 40}\nSAGE_TZ=Asia/Tokyo\n")
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text("SAGE_VOICE_KERNEL_TOKEN=\nREACHY_MINI_HOST=my-robot.local\nSAGE_VOICE_STYLE=calm\n")
        before = (self.root / ".env").read_text()
        for _ in range(2):
            self.install(Mac())
        self.assertEqual((self.root / ".env").read_text(), before)
        voice = self.read(self.settings)
        self.assertEqual(voice["SAGE_VOICE_KERNEL_TOKEN"], "r" * 40)  # an empty one is filled in
        self.assertEqual(voice["REACHY_MINI_HOST"], "my-robot.local")  # the owner's is kept
        self.assertEqual(voice["SAGE_VOICE_STYLE"], "calm")

    def test_a_kernel_with_no_token_for_the_robot_is_not_edited_and_says_what_to_add(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=lamp={'l' * 40}\n")
        mac = Mac()
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("reachy=", str(stop.exception))
        self.assertEqual(mac.ran, [])

    def test_a_missing_tool_stops_it_before_anything_runs_and_names_the_one_command_that_installs_it(self):
        mac = Mac(tools={"docker", "colima"})
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("brew install", str(stop.exception))
        for tool in ("uv", "ollama"):
            self.assertIn(tool, str(stop.exception))
        self.assertEqual(mac.ran, [])
        self.assertFalse((self.root / ".env").exists())

    def test_a_robot_that_does_not_answer_stops_it_before_anything_is_downloaded_or_written(self):
        mac = Mac(fails=("daemon/status",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac, robot="nobody.local")
        self.assertIn("nobody.local", str(stop.exception))
        self.assertEqual(len(mac.ran), 1)
        self.assertFalse((self.root / ".env").exists())

    def test_a_mac_without_docker_compose_stops_before_anything_is_downloaded_or_written(self):
        mac = Mac(fails=("compose version",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("brew install docker-compose", str(stop.exception))
        self.assertIn("cliPluginsExtraDirs", str(stop.exception))  # Homebrew's caveat: Docker does not find it otherwise
        self.assertEqual(len(mac.ran), 2, mac.ran)  # the robot's status and this check: no VM, no pull
        self.assertFalse((self.root / ".env").exists())
        self.assertFalse(self.settings.exists())

    def test_docker_that_does_not_answer_is_started_with_colima_big_enough_for_the_services(self):
        mac = Mac(fails=("colima info",))
        self.install(mac)
        self.assertLess(mac.index("colima start --cpu 4 --memory 8"), mac.index("ollama pull"))

    def test_docker_that_does_not_answer_and_no_colima_says_to_start_docker(self):
        mac = Mac(tools=TOOLS - {"colima"}, fails=("colima info",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("Docker", str(stop.exception))
        self.assertNotIn("ollama pull", " ".join(mac.ran))

    def test_an_ollama_that_does_not_answer_is_started_and_waited_for_before_the_pull(self):
        waits = []

        class Starting(Mac):  # Homebrew's Ollama: not running until started, and then not at once
            def __call__(self, command, check=True):
                if "brew services start ollama" in self.ran and len(waits) == 2:
                    self.fails = ()
                return super().__call__(command, check)
        mac = Starting(fails=("ollama list",))
        self.install(mac, wait=waits.append)
        self.assertLess(mac.index("brew services start ollama"), mac.index("ollama pull"))
        self.assertEqual(len(waits), 2)  # it asks again after each wait, and goes on as soon as there is an answer

    def test_an_ollama_that_answers_is_not_started(self):
        mac = Mac()
        self.install(mac, wait=self.fail)
        self.assertLess(mac.index("ollama list"), mac.index("ollama pull"))
        self.assertNotIn("brew services", " ".join(mac.ran))

    def test_an_ollama_that_never_answers_stops_it_before_the_pull_and_says_what_to_run(self):
        mac = Mac(fails=("ollama list",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac, wait=lambda seconds: None)
        self.assertIn("ollama serve", str(stop.exception))
        self.assertNotIn("ollama pull", " ".join(mac.ran))

    def test_the_speech_models_cache_is_there_before_the_voice_is_given_its_speech(self):
        seen = []
        root = self.root

        class Watching(Mac):
            def __call__(self, command, check=True):
                if "pocket-on" in command:
                    seen.append((root / ".deploy" / "hf").is_dir())
                return super().__call__(command, check)
        self.install(Watching())
        self.assertEqual(seen, [True])

    def test_a_step_that_fails_stops_the_rest_and_says_which(self):
        mac = Mac(fails=("pocket-on",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("pocket-on", str(stop.exception))
        self.assertNotIn("make sage-up", mac.ran)


if __name__ == "__main__":
    unittest.main()
