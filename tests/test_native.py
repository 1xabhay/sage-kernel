"""The kernel and the speech to text without Docker: what a new Mac gets, and what an install in Docker keeps.

Host-only (make source): the image ships without make/. Docker, launchd and Ollama are never reached: commands go
to a fake runner, and make runs with a temporary home. One test starts a real kernel, as launchd would, on a free
port with a temporary state folder and a model address nothing answers at.
"""

import contextlib
import io
import json
import os
import plistlib
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "Makefile").exists()  # the checkout, not the image
if SOURCE:
    sys.path.insert(0, str(ROOT / "make"))
    import install
    import native
    import restore
    import uninstall
    import updown

TOKEN = "t" * 40
JOBS = ("ai.sage.kernel", "ai.sage.reachy-stt", "ai.sage.reachy-pocket", "ai.sage.reachy-voice")


class Mac:
    """A Mac with no Docker: launchd's jobs, what answers on each port, and everything that was run."""

    def __init__(self, loaded=(), fails=(), silent=(), tools=("uv", "ollama", "brew")):
        self.loaded, self.fails, self.silent, self.tools, self.ran = set(loaded), fails, silent, tools, []

    def which(self, tool):
        return tool if tool in self.tools else None

    def __call__(self, command, check=True, stdin=None):
        line = " ".join(map(str, command))
        self.ran.append(line)
        code, out, job = int(any(piece in line for piece in self.fails)), "", line.rsplit("/", 1)[-1]
        if line.startswith("launchctl print "):
            code = 0 if job in self.loaded else 113
        elif line.startswith("launchctl bootstrap "):
            self.loaded.add(job.removesuffix(".plist"))
        elif line.startswith("launchctl bootout "):
            self.loaded.discard(job)
        elif "rev-parse" in line:
            out = "abc123abc123\n"
        elif command[0] == "curl" and "http_code" in line:
            up = {port for label, port in updown.PORTS.items() if label in self.loaded and label not in self.silent}
            port = int(re.search(r":(\d+)/", line)[1])
            out = ("401" if port == 8776 else "200") if port in up else "000"
        elif command[:2] == ["uv", "venv"]:
            python = Path(command[-1]) / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
        if check and code:
            raise SystemExit(f"{line}: failed")
        return SimpleNamespace(returncode=code, stdout=out, stderr="")

    def index(self, piece):
        return next(i for i, line in enumerate(self.ran) if piece in line)


@unittest.skipUnless(SOURCE, "checks the source tree; the image ships without make/")
class Native(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.root, self.state = self.home / "sage-kernel", self.home / "Library" / "Application Support" / "sage-kernel"
        self.agents, self.settings = self.home / "Library" / "LaunchAgents", self.home / "sage_voice" / ".env"
        for module in (install, updown):
            patch = mock.patch.object(module, "STATE", self.state)
            patch.start()
            self.addCleanup(patch.stop)
        self.agents.mkdir(parents=True)
        (self.root / install.VOICE).mkdir(parents=True)
        shutil.copy(ROOT / ".env.example", self.root)
        shutil.copy(ROOT / install.VOICE / ".env.example", self.root / install.VOICE)

    def plists(self, *jobs):
        for job in jobs:
            (self.agents / f"{job}.plist").write_text("")

    def journal(self):
        self.state.mkdir(parents=True, mode=0o700, exist_ok=True)
        with contextlib.closing(sqlite3.connect(self.state / "kernel.sqlite3")) as db:
            db.execute("pragma journal_mode=wal")
            db.executescript("create table if not exists journal (sequence integer); insert into journal values (7)")
        return self.state / "kernel.sqlite3"

    def install(self, mac, robot=""):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            install.install(mac, self.root, self.settings, robot, which=mac.which, wait=lambda s: None)
        return said.getvalue()

    # Which of the two an install is.

    def test_a_new_mac_gets_the_kernel_and_the_speech_natively_and_nothing_asks_for_docker(self):
        for tools in (("uv", "ollama"), ("uv", "ollama", "docker", "colima")):  # its Docker, for something else
            with self.subTest(tools=tools):
                mac = Mac(tools=tools, fails=("volume inspect", "docker --context colima info"))
                self.install(mac)
                ran = [line for line in mac.ran if "volume inspect" not in line and not line.endswith(" info")]
                self.assertNotRegex("\n".join(ran), r"docker|colima|make image|up-tag|services deploy")
                places = [mac.index(step) for step in ("ollama pull", "make native-on", "services stt-on SAGE_INSTALL=1",
                                                       "services pocket-on SAGE_INSTALL=1", "uv sync")]
                self.assertEqual(places, sorted(places))
                self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
                shutil.rmtree(self.state)
                (self.root / ".env").unlink()

    def test_an_install_in_docker_stays_there_by_its_volume_or_with_its_vm_off_by_its_settings(self):
        tools = ("uv", "ollama", "docker", "colima")
        for fails, settings in (((), False), (("volume inspect", "docker --context colima info"), True)):
            with self.subTest(settings=settings):
                if settings:
                    (self.root / ".env").write_text(f"SAGE_DEVICES=mac={TOKEN}\n")
                mac = Mac(tools=tools, fails=fails)
                said = self.install(mac)
                self.assertIn("make image", mac.ran)
                self.assertFalse([line for line in mac.ran if "native-on" in line or "stt-on" in line])
                self.assertFalse(self.state.exists())
                self.assertIn("stays in Docker", said)
                (self.root / ".env").unlink()

    def test_a_native_install_that_stopped_half_way_goes_on_natively_whatever_docker_is_there(self):
        mac = Mac(tools=("uv", "ollama", "docker", "colima"), fails=("ollama pull",))
        self.state.mkdir(parents=True)
        for _ in range(2):
            with self.assertRaises(SystemExit):
                self.install(mac)
        self.assertNotIn("docker", "\n".join(mac.ran))

    # The kernel's job.

    def on(self, mac, commit="HEAD"):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            native.on(mac, self.root, self.agents, self.state, commit, "501", self.home / "log", wait=lambda s: None)
        return said.getvalue()

    def job(self):
        return plistlib.loads((self.agents / "ai.sage.kernel.plist").read_bytes())

    def test_the_job_runs_an_export_of_one_commit_on_loopback_with_its_state_in_one_private_folder(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=mac={TOKEN}\n")
        mac = Mac()
        self.on(mac)
        job, app = self.job(), self.root / ".deploy" / "kernel" / "abc123abc123"
        env = job["EnvironmentVariables"]
        self.assertEqual((job["Label"], job["KeepAlive"], job["RunAtLoad"], job["Umask"]), ("ai.sage.kernel", True, True, 0o77))
        self.assertEqual(job["WorkingDirectory"], str(app))
        self.assertEqual((env["SAGE_DEVICE_BIND"], env["SAGE_DEVICE_PORT"], env["SAGE_STATE_DIR"]),
                         ("127.0.0.1", "8776", str(self.state)))
        self.assertNotIn(TOKEN, str(job))  # the settings stay in .env, mode 600
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(mac.loaded, {"ai.sage.kernel"})
        self.assertIn("archive", mac.ran[mac.index("archive")])
        if shutil.which("plutil"):
            subprocess.run(["plutil", "-lint", "-s", str(self.agents / "ai.sage.kernel.plist")], check=True)
        mac.ran.clear()
        self.on(mac)  # the same commit again: its export is not written again
        self.assertFalse([line for line in mac.ran if "archive" in line or "uv venv" in line])

    def test_a_journal_is_copied_before_its_kernel_is_stopped_and_a_failed_copy_stops_it(self):
        self.journal()
        mac = Mac(loaded={"ai.sage.kernel"})
        self.on(mac)
        self.assertLess(mac.index("make backup"), mac.index("launchctl bootout"))
        mac = Mac(loaded={"ai.sage.kernel"}, fails=("make backup",))
        with self.assertRaises(SystemExit):
            self.on(mac)
        self.assertEqual(mac.loaded, {"ai.sage.kernel"})

    def test_another_program_on_the_port_stops_it_and_no_job_is_written(self):
        class Busy(Mac):
            def __call__(self, command, check=True, stdin=None):
                done = super().__call__(command, check, stdin)
                return SimpleNamespace(returncode=0, stdout="401") if command[0] == "curl" else done
        with self.assertRaisesRegex(SystemExit, "8776"):
            self.on(Busy())
        self.assertFalse((self.agents / "ai.sage.kernel.plist").exists())

    def test_a_kernel_that_never_answers_stops_it_and_names_the_log_and_the_way_back(self):
        with self.assertRaisesRegex(SystemExit, r"(?s)log.*make native-on SHA="):
            self.on(Mac(silent=("ai.sage.kernel",)))

    def test_the_settings_are_read_as_compose_reads_them_and_docker_s_name_for_this_mac_is_loopback(self):
        (self.root / ".env").write_text("# a comment\nSAGE_PLACE=\"New York\"\nSAGE_TZ=\nSAGE_DEVICE_BIND=0.0.0.0\n"
                                        "SAGE_MODEL_URL=http://host.docker.internal:11434\n")
        with mock.patch.dict(os.environ, {"SAGE_DEVICE_BIND": "127.0.0.1"}, clear=True):
            native.settings(self.root / ".env")
            self.assertEqual(dict(os.environ), {
                "SAGE_PLACE": "New York", "SAGE_DEVICE_BIND": "127.0.0.1", "SAGE_MODEL": "qwen3:4b-instruct",
                "SAGE_MODEL_URL": "http://127.0.0.1:11434", "SAGE_EMBED_MODEL": "all-minilm"})

    def test_recall_by_meaning_is_on_unless_the_owner_set_the_embedding_model_even_to_empty(self):
        for line, want in (("SAGE_EMBED_MODEL=\n", ""), ("SAGE_EMBED_MODEL=nomic-embed-text\n", "nomic-embed-text")):
            (self.root / ".env").write_text(line)
            with self.subTest(line=line), mock.patch.dict(os.environ, {}, clear=True):
                native.settings(self.root / ".env")
                self.assertEqual(os.environ.get("SAGE_EMBED_MODEL", ""), want)

    def test_the_log_is_cut_at_its_limit_and_one_older_part_is_kept(self):
        log = self.home / "kernel.log"
        with log.open("a") as file:
            file.write("x" * 100)
            file.flush()
            native.trim(file.fileno(), log, 100)
            self.assertEqual(log.stat().st_size, 100)
            file.write("y")
            file.flush()
            native.trim(file.fileno(), log, 100)
            file.write("after")
        self.assertEqual((log.read_text(), Path(f"{log}.old").read_text()), ("after", "x" * 100 + "y"))

    @unittest.skipUnless(sys.platform == "darwin" and sys.version_info >= (3, 12), "macOS's sandbox, the kernel's Python")
    def test_a_real_kernel_starts_as_launchd_starts_it_and_the_sandbox_holds_it(self):
        (self.root / ".env").write_text(f"SAGE_DEVICES=mac={TOKEN}\nSAGE_MODEL_URL=http://127.0.0.1:9\n")
        (self.home / "diary").write_text("private")
        app, log = self.root / ".deploy" / "kernel" / "x", self.home / "kernel.log"
        for part in ("sage", "make"):
            shutil.copytree(ROOT / part, app / part)
        (app / ".venv" / "bin").mkdir(parents=True)
        (app / ".venv" / "bin" / "python").symlink_to(sys.executable)
        self.state.mkdir(parents=True)
        with mock.patch.object(Path, "home", return_value=self.home):
            job = native.job(app, self.root, self.state, log)
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        env = {**job["EnvironmentVariables"], "SAGE_DEVICE_PORT": str(port), "PATH": "/usr/bin:/bin", "HOME": str(self.home)}
        with log.open("a") as out:
            kernel = subprocess.Popen(job["ProgramArguments"], cwd=app, env=env, stdout=out, stderr=out)
        try:
            code = None
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=2)
                except urllib.error.HTTPError as error:
                    code = error.code
                    break
                except OSError:
                    time.sleep(0.1)
            self.assertEqual(code, 401, log.read_text())
            hello = urllib.request.Request(f"http://127.0.0.1:{port}/v1/hello", headers={
                "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
                data=json.dumps({"protocols": [1], "manifest": {"senses": ["speech"], "tools": []}}).encode())
            self.assertEqual(json.load(urllib.request.urlopen(hello, timeout=5))["protocol"], 1)
        finally:
            kernel.terminate()
            kernel.wait(10)
        self.assertEqual(stat.S_IMODE((self.state / "kernel.sqlite3").stat().st_mode), 0o600)
        # The same sandbox around what a kernel must never do.
        python = job["ProgramArguments"].index(str(app / ".venv" / "bin" / "python"))
        tries = (f"open({str(self.home / 'made')!r}, 'w')", f"open({str(self.home / 'diary')!r}).read()",
                 f"open({str(app / 'make' / 'native.py')!r}, 'a')",
                 "__import__('os').execv('/bin/sh', ['sh', '-c', 'true'])")
        for code in (*tries, f"open({str(self.state / 'fine')!r}, 'w')"):
            done = subprocess.run([*job["ProgramArguments"][:python + 1], "-c", code], cwd=app, env=env,
                                  capture_output=True, text=True, check=False)
            with self.subTest(code=code):
                if code in tries:
                    self.assertIn("Operation not permitted", done.stderr)
                else:
                    self.assertEqual(done.returncode, 0, done.stderr)

    # On, off, gone, and the journal.

    def test_up_waits_for_each_service_before_the_next_and_a_mac_with_no_robot_has_no_voice_job(self):
        self.plists(*JOBS[:3])
        mac = Mac()
        updown.up(mac, self.agents, "501", sleep=lambda s: None, native=True)
        self.assertEqual(mac.loaded, set(JOBS[:3]))
        self.plists(JOBS[3])
        mac = Mac(silent=("ai.sage.reachy-stt",))
        with self.assertRaisesRegex(SystemExit, "ai.sage.reachy-stt"):
            updown.up(mac, self.agents, "501", sleep=lambda s: None, native=True)
        self.assertNotIn("ai.sage.reachy-voice", mac.loaded)  # no voice on a service that is not up
        self.assertNotRegex("\n".join(mac.ran), "docker|colima")

    def test_up_before_an_install_says_to_install(self):
        with self.assertRaisesRegex(SystemExit, "ai.sage.kernel.*make install"):
            updown.up(Mac(), self.agents, "501", native=True)

    def test_down_copies_the_journal_then_turns_every_job_off_for_good(self):
        self.journal()
        mac = Mac(loaded=JOBS)
        updown.down(mac, "501", native=True)
        self.assertLess(mac.index("make backup"), mac.index("launchctl disable"))
        self.assertLess(mac.index("bootout gui/501/ai.sage.reachy-voice"), mac.index("bootout gui/501/ai.sage.kernel"))
        for job in JOBS:
            self.assertIn(f"launchctl disable gui/501/{job}", mac.ran)
        self.assertEqual(mac.loaded, set())
        self.assertNotRegex("\n".join(mac.ran), "docker|colima")

    def uninstall(self, mac):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            uninstall.uninstall(mac, self.root, self.agents, self.settings, "501", wait=lambda s: None, state=self.state)
        return said.getvalue()

    def test_uninstall_removes_the_jobs_keeps_the_memory_and_says_how_to_delete_it(self):
        journal = self.journal()
        self.plists(*JOBS)
        mac = Mac(loaded=JOBS)
        said = self.uninstall(mac)
        self.assertLess(mac.index("make backup"), mac.index("launchctl bootout"))
        self.assertEqual((mac.loaded, list(self.agents.iterdir())), (set(), []))
        self.assertTrue(journal.exists())
        self.assertIn(f"rm -rf '{self.state}'", said)
        self.assertNotRegex(said + "\n".join(mac.ran), "(?i)docker|colima")
        with self.assertRaisesRegex(SystemExit, "nothing was removed"):
            self.uninstall(Mac(loaded=JOBS, fails=("make backup",)))
        self.uninstall(Mac(fails=("make backup",)))  # after make sage-down, as the message says

    def test_restore_moves_the_journal_aside_and_is_refused_while_the_kernel_runs(self):
        journal, backup = self.journal(), self.home / "copy.sqlite3"
        before = journal.read_bytes()
        with contextlib.closing(sqlite3.connect(backup)) as db:
            db.executescript("create table journal (sequence integer); insert into journal values (1), (2)")
        with self.assertRaisesRegex(SystemExit, "sage-down"):
            restore.restore(Mac(loaded={"ai.sage.kernel"}), backup, "now", self.state)

        def run(command, check=True, stdin=None):
            return Mac()(command) if command[0] == "launchctl" else restore._run(command, check, stdin)
        with mock.patch.object(Mac, "__call__", lambda *_: SimpleNamespace(returncode=113, stdout="")):
            said = restore.restore(run, backup, "now", self.state)
        self.assertIn("2 rows to sequence 2", said)
        self.assertEqual(journal.read_bytes(), backup.read_bytes())
        self.assertEqual((self.state / "kernel.sqlite3.before-restore-now").read_bytes(), before)

    def make(self, *args):
        """The real Makefile on a throwaway main checkout, with a docker that fails if it is ever asked."""
        shutil.copy(ROOT / "Makefile", self.root)
        tools = self.home / "bin"
        tools.mkdir(exist_ok=True)
        (tools / "docker").write_text(f"#!/bin/sh\necho \"$*\" >> '{self.home}/asked'\nexit 1\n")
        (tools / "docker").chmod(0o755)
        return subprocess.run(["make", "-s", *args, f"PYTHON={sys.executable}"], cwd=self.root, capture_output=True,
                              text=True, check=False, env={"HOME": str(self.home), "PATH": f"{tools}:/usr/bin:/bin"})

    def test_make_backup_copies_the_native_journal_private_and_whole_and_never_asks_docker(self):
        self.state.mkdir(parents=True)
        self.assertIn("nothing to back up", self.make("backup").stdout)
        self.journal()
        done = self.make("backup")
        self.assertEqual(done.returncode, 0, done.stderr)
        (copy,) = (self.root / ".backups").iterdir()
        self.assertEqual(stat.S_IMODE(copy.stat().st_mode), 0o600)
        self.assertEqual(restore.check(copy), (1, 7))
        self.assertFalse((self.home / "asked").exists())

    def test_native_on_never_turns_an_install_in_docker_into_an_empty_native_one(self):
        (self.root / "make").mkdir()
        for name in ("native.py", "updown.py"):
            shutil.copy(ROOT / "make" / name, self.root / "make")
        done = self.make("native-on", "SHA=HEAD")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("make install", done.stderr)
        self.assertFalse(self.state.exists())

    def test_the_docker_only_targets_refuse_on_a_native_install_and_say_what_to_run(self):
        self.state.mkdir(parents=True)
        for target in ("deploy", "up", "up-tag", "down", "latency"):
            done = self.make(target, "SAGE_TAG=x")
            with self.subTest(target=target):
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("without Docker", done.stderr)
        self.assertFalse((self.home / "asked").exists())

    @unittest.skipUnless(shutil.which("plutil"), "reads the job's plist with macOS's plutil")
    def test_make_memory_reads_the_native_journal_with_the_kernel_that_runs_and_docker_s_through_docker(self):
        app = self.home / "app"
        (app / ".venv" / "bin").mkdir(parents=True)
        (app / ".venv" / "bin" / "python").write_text('#!/bin/sh\necho "$PWD|$SAGE_STATE_DIR|$*"\n')
        (app / ".venv" / "bin" / "python").chmod(0o755)
        (self.agents / "ai.sage.kernel.plist").write_bytes(plistlib.dumps({"WorkingDirectory": str(app)}))
        self.make("memory")
        self.assertIn("exec sage-kernel-kernel-1 python -m sage memory list", (self.home / "asked").read_text())
        self.state.mkdir(parents=True)
        for args, ran in (((), "list"), (('ARGS=edit 3 "two words"',), "edit 3 two words")):
            self.assertEqual(self.make("memory", *args).stdout.strip(), f"{app}|{self.state}|-m sage memory {ran}")

    def test_prune_asks_no_docker_on_a_native_install(self):
        self.state.mkdir(parents=True)
        done = subprocess.run([sys.executable, str(ROOT / "make" / "prune.py"), str(self.root)], capture_output=True,
                              text=True, check=False, env={"HOME": str(self.home), "PATH": "/nowhere"})
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
