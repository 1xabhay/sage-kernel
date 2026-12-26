"""make install ROBOT=<host>: from a fresh clone to a talking robot, in one command.

Host-only (make source): the image ships without make/. Nothing here touches Docker, launchd, Ollama
or a robot: every command goes to a fake runner that records it and answers from a table.
"""

import contextlib
import io
import json
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import install

TOOLS = {"docker", "uv", "ollama", "colima", "brew"}
ORDER = ("curl", "colima info", "ollama pull qwen3:4b-instruct", "ollama pull all-minilm", "daemon/start?wake_up=false",
         "start sage-kernel-kernel-1", "make image", "make backup", "make up-tag", "services deploy SHA=HEAD",
         "services pocket-on", "reachy_sage_voice deploy", "make sage-up")
NO_ROBOT = ("compose version", "colima info", "ollama pull qwen3:4b-instruct", "ollama pull all-minilm", "start sage-kernel-kernel-1", "make image",
            "make backup", "make up-tag", "services deploy SHA=HEAD", "services pocket-on", "uv sync --directory")
TALK = "sage talk"  # bin/sage, linked by make/install.py link()
URLS = {"SAGE_VOICE_KERNEL_URL": "http://127.0.0.1:8776", "SAGE_VOICE_STT_URL": "http://127.0.0.1:8781",
        "SAGE_VOICE_TTS_URL": "http://127.0.0.1:8782"}


class Mac:
    """A Mac with Sage in Docker, as the installer sees it (a new one: tests/test_native.py): the tools it has, what fails, and everything that was run."""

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
        self.docker, self.plugins = Path(folder.name) / "home" / ".docker" / "config.json", Path(folder.name) / "plugins"
        for name, value in (("DOCKER_CONFIG", self.docker), ("PLUGINS", self.plugins),
                            ("STATE", Path(folder.name) / "state"),
                            ("APPS", Path(folder.name) / "home" / "Applications")):  # never the real home's
            patch = mock.patch.object(install, name, value, create=True)
            patch.start()
            self.addCleanup(patch.stop)
        voice = self.root / install.VOICE
        voice.mkdir(parents=True)
        (self.root / ".env.example").write_text(
            "SAGE_DEVICES=reachy=replace-with-a-32-plus-character-token\nSAGE_MODEL=qwen3:4b-instruct\nSAGE_EMBED_MODEL=all-minilm\nSAGE_TZ=\n")
        (voice / ".env.example").write_text(
            "".join(f"{key}={url}\n" for key, url in URLS.items()) + "SAGE_VOICE_KERNEL_TOKEN=\n")

    def install(self, mac, robot="reachy-mini.local", **more):
        with contextlib.redirect_stdout(io.StringIO()) as said:  # each step is printed as it starts
            install.install(mac, self.root, self.settings, robot, which=mac.which, zone="Europe/Paris", **more)
        return said.getvalue()

    def devices(self):
        return dict(device.split("=", 1) for device in self.read(self.root / ".env")["SAGE_DEVICES"].split(","))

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

    def test_the_embedding_model_is_pulled_unless_the_owner_turned_it_off(self):
        for kept, pulled in (("", True), ("SAGE_EMBED_MODEL=\n", False), ("SAGE_EMBED_MODEL=nomic-embed-text\n", None)):
            with self.subTest(kept=kept):
                (self.root / ".env").write_text(f"SAGE_DEVICES=reachy={'r' * 40}\n{kept}")
                mac = Mac()
                self.install(mac)
                ran = " ".join(mac.ran)
                self.assertEqual("ollama pull all-minilm" in ran, bool(pulled), mac.ran)
                if pulled is None:
                    self.assertIn("ollama pull nomic-embed-text", ran)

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
        self.assertEqual(len(mac.ran), 3, mac.ran)  # the robot's status, the volume and this check: no VM, no pull
        self.assertFalse((self.root / ".env").exists())
        self.assertFalse(self.settings.exists())

    def test_homebrews_compose_that_docker_does_not_find_yet_is_pointed_to_and_the_install_goes_on(self):
        self.plugins.mkdir()
        (self.plugins / "docker-compose").touch()
        mac = Mac()
        # Docker finds the plugin once its settings name the directory (tried on docker 2026-12-20, empty settings).
        mac.fails = type("Fails", (), {"__iter__": lambda _: iter(() if self.docker.exists() else ("compose version",))})()
        self.install(mac)
        self.assertEqual(json.loads(self.docker.read_text()), {"cliPluginsExtraDirs": [str(self.plugins)]})
        self.assertLess(mac.index("compose version"), mac.index("ollama pull"))

    def test_docker_settings_that_are_there_are_the_owners_and_are_not_edited(self):
        self.plugins.mkdir()
        (self.plugins / "docker-compose").touch()
        self.docker.parent.mkdir(parents=True)
        self.docker.write_text('{"auths": {}}')
        with self.assertRaises(SystemExit) as stop:
            self.install(Mac(fails=("compose version",)))
        self.assertIn("cliPluginsExtraDirs", str(stop.exception))
        self.assertEqual(self.docker.read_text(), '{"auths": {}}')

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

    def test_the_language_model_is_loaded_last_so_the_first_reply_is_not_the_slow_one(self):
        for robot in ("", "reachy-mini.local"):
            with self.subTest(robot=robot):
                (self.root / ".env").unlink(missing_ok=True)  # each case is another Mac
                self.settings.unlink(missing_ok=True)
                mac = Mac()
                self.install(mac, robot=robot)
                last = mac.ran[-1]  # never a real model: the fake runner answers
                self.assertIn("127.0.0.1:11434/api/generate", last)
                self.assertIn('"model": "qwen3:4b-instruct"', last)
                self.assertIn('"keep_alive"', last)
        busy = Mac(fails=("api/generate",))
        self.assertIn("sage: installed", self.install(busy, robot=""))  # a warm-up that fails stops nothing

    def test_a_step_that_fails_stops_the_rest_and_says_which(self):
        mac = Mac(fails=("pocket-on",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("pocket-on", str(stop.exception))
        self.assertNotIn("make sage-up", mac.ran)

    def test_with_no_robot_the_kernel_the_speech_and_the_voice_s_environment_come_in_order(self):
        mac = Mac()
        self.install(mac, robot="")
        places = [mac.index(piece) for piece in NO_ROBOT]
        self.assertEqual(places, sorted(places), mac.ran)

    def test_with_no_robot_nothing_is_asked_of_a_robot_and_no_robot_s_voice_is_deployed_or_started(self):
        mac = Mac()
        self.install(mac, robot="")
        ran = "\n".join(mac.ran)
        for piece in ("8000/api/daemon", "reachy_sage_voice deploy", "sage-up", "launchctl"):  # the robot's daemon
            self.assertNotIn(piece, ran)

    def test_with_no_robot_the_kernel_and_the_mac_s_body_get_one_new_token_and_the_body_its_addresses(self):
        self.install(Mac(), robot="")
        voice = self.read(self.settings)
        self.assertEqual(list(self.devices()), ["mac"])  # a fresh install: no robot's token
        self.assertNotIn("replace-with", (self.root / ".env").read_text())
        token = self.devices()["mac"]
        self.assertGreaterEqual(len(token), 32)
        self.assertNotIn("replace", token)
        self.assertEqual(self.read(self.root / ".env")["SAGE_TZ"], "Europe/Paris")
        self.assertEqual(voice["SAGE_VOICE_LOCAL_TOKEN"], token)
        self.assertEqual({key: voice[key] for key in URLS}, URLS)
        self.assertFalse(voice["SAGE_VOICE_KERNEL_TOKEN"])  # the robot's, and there is none
        self.assertNotIn("REACHY_MINI_HOST", voice)
        for file in (self.root / ".env", self.settings):
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600, file)

    def test_with_no_robot_a_kernel_with_other_devices_keeps_them_and_gains_the_mac_once(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=lamp={'l' * 40},reachy={'r' * 40}\nSAGE_TZ=Asia/Tokyo\n")
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(f"SAGE_VOICE_KERNEL_TOKEN={'r' * 40}\nREACHY_MINI_HOST=my-robot.local\n")
        self.install(Mac(), robot="")
        devices, kernel, voice = self.devices(), self.read(self.root / ".env"), self.read(self.settings)
        self.assertEqual(list(devices), ["lamp", "reachy", "mac"])
        self.assertEqual((devices["lamp"], devices["reachy"]), ("l" * 40, "r" * 40))
        self.assertGreaterEqual(len(devices["mac"]), 32)
        self.assertEqual(kernel["SAGE_TZ"], "Asia/Tokyo")
        self.assertEqual(voice["SAGE_VOICE_LOCAL_TOKEN"], devices["mac"])
        self.assertEqual(voice["SAGE_VOICE_KERNEL_TOKEN"], "r" * 40)  # the robot's voice keeps its own
        self.assertEqual(voice["REACHY_MINI_HOST"], "my-robot.local")
        self.assertEqual({key: voice[key] for key in URLS}, URLS)  # the owner's file had none
        for file in (self.root / ".env", self.settings):
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600, file)
        once = [(self.root / ".env").read_text(), self.settings.read_text()]
        self.install(Mac(), robot="")
        self.assertEqual([(self.root / ".env").read_text(), self.settings.read_text()], once)

    def test_with_no_robot_a_token_the_mac_has_is_kept(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=mac={'m' * 40}\n")
        self.install(Mac(), robot="")
        self.assertEqual(self.read(self.root / ".env")["SAGE_DEVICES"], "mac=" + "m" * 40)
        self.assertEqual(self.read(self.settings)["SAGE_VOICE_LOCAL_TOKEN"], "m" * 40)

    def test_with_no_robot_a_placeholder_never_stays_in_the_kernel_s_devices(self):
        # The placeholder is in .env.example, so public: the kernel would take it as a device's token.
        placeholder = "reachy=replace-with-a-32-plus-character-token"
        for had, kept in ((f"{placeholder},lamp={'l' * 40}", {"lamp": "l" * 40}),
                          (f"mac={'m' * 40},{placeholder}", {"mac": "m" * 40}),
                          (placeholder, {})):
            with self.subTest(had=had):
                (self.root / ".env").write_text(f"SAGE_DEVICES={had}\nSAGE_TZ=Asia/Tokyo\n")
                self.install(Mac(), robot="")
                devices = self.devices()
                self.assertNotIn("replace-with", (self.root / ".env").read_text())
                self.assertEqual({name: devices[name] for name in kept}, kept)
                self.assertEqual(set(devices), {*kept, "mac"})
                self.assertGreaterEqual(len(devices["mac"]), 32)
                self.assertEqual(self.read(self.root / ".env")["SAGE_TZ"], "Asia/Tokyo")
                self.assertEqual(stat.S_IMODE((self.root / ".env").stat().st_mode), 0o600)
                self.settings.unlink()  # the next case is another Mac

    def test_with_no_robot_it_ends_with_the_command_to_type_next_and_opens_no_microphone(self):
        mac = Mac()
        end = self.install(mac, robot="").splitlines()[-2:]
        self.assertIn(TALK, end[0] + end[1])
        self.assertIn("headphones for the first try", end[0] + end[1])
        self.assertNotIn("robot", end[0] + end[1])
        self.assertFalse([line for line in mac.ran if " talk" in line or "reachy_sage_voice.local" in line])

    def test_a_mac_that_later_gets_a_robot_installs_it_over_this_once_the_kernel_has_its_token(self):
        self.install(Mac(), robot="")
        mine = self.devices()["mac"]
        env = self.root / ".env"
        env.write_text(env.read_text().replace("SAGE_DEVICES=", f"SAGE_DEVICES=reachy={'r' * 40},"))
        mac = Mac()
        self.install(mac)
        voice = self.read(self.settings)
        self.assertEqual(self.devices(), {"reachy": "r" * 40, "mac": mine})
        self.assertEqual((voice["SAGE_VOICE_KERNEL_TOKEN"], voice["SAGE_VOICE_LOCAL_TOKEN"]), ("r" * 40, mine))
        self.assertEqual(voice["REACHY_MINI_HOST"], "reachy-mini.local")
        self.assertIn("make sage-up", mac.ran)

    def test_an_install_that_stops_says_why_and_then_where_to_report_it(self):
        # No tool is on this PATH, so it stops at its first check: nothing is run or written.
        done = subprocess.run([sys.executable, str(ROOT / "make" / "install.py")], cwd=self.root, check=False,
                              env={"PATH": "", "HOME": str(self.root)}, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        why, where = done.stderr.strip().splitlines()
        self.assertIn("brew install", why)
        self.assertIn("https://github.com/1xabhay/sage-kernel/issues/new?template=install.yml", where)
        self.assertTrue((ROOT / ".github" / "ISSUE_TEMPLATE" / "install.yml").exists())

    def test_each_part_starts_with_a_plain_step_header_that_counts_and_says_how_big_it_is(self):
        for robot, last in (("", "uv sync"), ("reachy-mini.local", "make sage-up")):
            for tools in (TOOLS, TOOLS - {"docker"}):  # in Docker, and native
                with self.subTest(robot=robot, docker="docker" in tools):
                    (self.root / ".env").unlink(missing_ok=True)  # each case is another Mac
                    self.settings.unlink(missing_ok=True)
                    said = self.install(Mac(tools=tools), robot=robot)
                    steps = re.findall(r"(?m)^Step (\d) of (\d): (.+)$", said)
                    self.assertEqual([(n, of) for n, of, _ in steps], [(str(i), "4") for i in range(1, 5)], said)
                    self.assertIn("2.4 GB", steps[0][2])
                    self.assertIn("1.8 GB", steps[2][2])
                    self.assertLess(said.index("about 6 GB"), said.index("Step 1 of"))  # the whole wait, said before any of it
                    self.assertLess(said.index("Step 1 of"), said.index("ollama pull"))
                    self.assertLess(said.index("Step 3 of"), said.index("pocket-on"))
                    self.assertLess(said.index("Step 4 of"), said.index(last))

    def test_an_install_runs_no_test_suite_on_this_mac_ci_ran_them_at_the_commit(self):
        for robot, deploys in (("reachy-mini.local", 3), ("", 2)):
            with self.subTest(robot=robot):
                mac = Mac()
                self.install(mac, robot=robot)
                for tested in ("make up", "make deploy", "make test"):  # make up is image, test, backup, up
                    self.assertNotIn(tested, mac.ran)
                self.assertIn("sh -c SAGE_TAG=$(git rev-parse --short=12 HEAD) make up-tag", mac.ran)  # HEAD's image
                told = [line for line in mac.ran if line.startswith("make -C")]  # the deploys that test first
                self.assertEqual(len(told), deploys, told)
                for line in told:
                    self.assertTrue(line.endswith(" SAGE_INSTALL=1"), line)
                (self.root / ".env").unlink()  # the next case is another Mac
                self.settings.unlink()

    def test_a_journal_that_cannot_be_copied_stops_the_install_before_the_kernel_is_replaced(self):
        mac = Mac(fails=("make backup",))
        with self.assertRaises(SystemExit) as stop:
            self.install(mac)
        self.assertIn("make backup", str(stop.exception))
        self.assertIn("make image", mac.ran)
        self.assertFalse([line for line in mac.ran if "up-tag" in line or "make up" == line])

    def test_after_an_uninstall_the_kept_memory_does_not_stop_a_new_install(self):
        # make backup reads the journal through a running kernel, and refuses a volume without one. After make
        # uninstall the volume is there and the container is not: no kernel is replaced, so nothing is copied.
        # A container that is there, running or not, is still never replaced without a copy.
        bin_ = self.root / "bin"
        bin_.mkdir()
        (bin_ / "docker").write_text('#!/bin/sh\nexit "$NO_CONTAINER"\n')
        (bin_ / "make").write_text('#!/bin/sh\necho "make $*"\nexit 1\n')  # a backup that fails
        for fake in bin_.iterdir():
            fake.chmod(0o755)
        for gone, code, said in (("1", 0, "no new copy"), ("0", 1, "make backup")):
            with self.subTest(no_container=gone):
                done = subprocess.run(install.BACKUP, env={"PATH": str(bin_), "NO_CONTAINER": gone},
                                      executable="/bin/sh", capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertIn(said, done.stdout)
        mac = Mac()
        self.install(mac)
        self.assertIn(" ".join(install.BACKUP), mac.ran)

    def test_make_install_with_no_robot_named_runs_the_installer_and_asks_for_none(self):
        recipe = subprocess.run(["make", "-n", "install", "ROBOT="], cwd=ROOT, capture_output=True, text=True,
                                check=False)
        self.assertIn('make/install.py ""', recipe.stdout, recipe.stderr)
        self.assertNotIn("usage", recipe.stdout)


def app_plist(bundle: Path, ident: str) -> None:
    """A Sage.app as far as the installer looks: its Info.plist with this bundle id."""
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": ident}))


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class MacApp(unittest.TestCase):
    """Sage.app: built here by a fake app/mac/build.sh (never swiftc), put in a temporary home's Applications."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.apps = Path(folder.name) / "sage-kernel", Path(folder.name) / "home" / "Applications"
        (self.root / "app" / "mac").mkdir(parents=True)
        self.build("ai.sage.app")

    def build(self, ident, code=0):
        """The fake build script: writes <folder>/Sage.app with this bundle id, and exits with code."""
        (self.root / "app" / "mac" / "build.sh").write_text(
            f'mkdir -p "$1/Sage.app/Contents" && echo built > "$1/Sage.app/Contents/new"\n'
            f'python3 -c "import plistlib,sys; sys.stdout.buffer.write(plistlib.dumps({{\'CFBundleIdentifier\': \'{ident}\'}}))" '
            f'> "$1/Sage.app/Contents/Info.plist"\nexit {code}\n')

    def app(self):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            done = install.mac_app(self.root, "sage", self.apps)
        return done, said.getvalue()

    def test_the_app_is_built_and_put_in_applications(self):
        done, _ = self.app()
        self.assertTrue(done)
        self.assertEqual((self.apps / "Sage.app" / "Contents" / "new").read_text(), "built\n")

    def test_an_older_sage_app_of_ours_is_replaced(self):
        app_plist(self.apps / "Sage.app", "ai.sage.app")
        (self.apps / "Sage.app" / "Contents" / "old").write_text("")
        self.assertTrue(self.app()[0])
        self.assertTrue((self.apps / "Sage.app" / "Contents" / "new").exists())
        self.assertFalse((self.apps / "Sage.app" / "Contents" / "old").exists())

    def test_a_build_that_fails_installs_nothing_and_says_to_talk_with_sage_talk_in_one_line(self):
        self.build("ai.sage.app", code=1)
        done, said = self.app()
        self.assertFalse(done)
        self.assertFalse((self.apps / "Sage.app").exists())
        self.assertEqual(len(said.splitlines()), 1, said)
        self.assertIn("sage talk", said)

    def test_another_sage_app_is_kept_and_said_so(self):
        app_plist(self.apps / "Sage.app", "local.sage.talk")
        done, said = self.app()
        self.assertFalse(done)
        self.assertEqual(install.bundle_id(self.apps / "Sage.app"), "local.sage.talk")
        self.assertFalse((self.apps / "Sage.app" / "Contents" / "new").exists())
        self.assertIn("kept", said)

    def test_the_install_ends_with_the_app_when_it_is_there_and_with_sage_talk_either_way(self):
        for there in (True, False):
            with self.subTest(app=there), mock.patch.object(install, "mac_app", return_value=there), \
                    mock.patch.object(install.sys, "platform", "darwin"):
                case = Install("test_a_step_that_fails_stops_the_rest_and_says_which")
                case.setUp()
                self.addCleanup(case.doCleanups)
                end = case.install(Mac(), robot="").splitlines()[-2:]
                self.assertIn(TALK, "\n".join(end))
                self.assertEqual("Open Sage from Applications" in end[0], there, end)

    def test_with_a_robot_no_app_is_built(self):
        with mock.patch.object(install, "mac_app") as app, mock.patch.object(install.sys, "platform", "darwin"):
            case = Install("test_a_step_that_fails_stops_the_rest_and_says_which")
            case.setUp()
            self.addCleanup(case.doCleanups)
            case.install(Mac())
        app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
