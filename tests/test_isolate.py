#!/usr/bin/env python3
"""What a test can reach on this computer, whatever the session that runs it lends to it."""
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402  before anything of the plugin is loaded


class Isolate(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.called = self.tmp / "called"
        decoy = f'#!/bin/sh\necho "$0" >> "{self.called}"\n'
        for name in ("project/win/open.sh", "home/.claude/skills/win/open.sh", "bin/claude", "bin/launchctl"):
            file = self.tmp / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(decoy)
            file.chmod(0o755)
        (self.tmp / "project/.context/profiles").mkdir(parents=True)
        (self.tmp / "project/.context/profiles/coordinator.json").write_text(json.dumps({"window_commands": "win", "coordinator": "hub"}))
        project = str(self.tmp / "project")
        self.lent = {**os.environ, "HOME": str(self.tmp / "home"), "AIDEX_COORDINATOR_PROJECT": project, "CLAUDE_PROJECT_DIR": project,
                     "AIDEX_COORDINATOR_SETTINGS": f"{project}/worker.json", "AIDEX_COORDINATOR_WORKER": "hub", "PERSONAL_COORDINATOR": "hub",
                     "CLAUDE_CONFIG_DIR": str(self.tmp / "home/.claude"), "CLAUDE_CODE_MESSAGING_SOCKET": "/x.sock", "CLAUDE_PID": "1",
                     "CLAUDECODE": "1", "NO_CLAUDE_RESTORE": "1"}

    def test_a_test_run_by_a_worker_session_never_calls_its_window_command(self):
        """One test of the file that opened real sessions, run alone and by name: both start with the variables of a worker."""
        for command in (["tests/test_open_worker.py", "Prompt.test_a_complete_prompt_opens"],
                        ["-m", "unittest", "tests.test_open_worker.Prompt.test_a_complete_prompt_opens"]):
            with self.subTest(command=command):
                r = subprocess.run([sys.executable, *command], cwd=ROOT, env=self.lent, capture_output=True, text=True, timeout=60)
                self.assertFalse(self.called.exists(), "the window command of the lent profile was called")
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_test_file_is_isolated_before_it_loads_anything(self):
        for file in sorted((ROOT / "tests").glob("test_*.py")):
            with self.subTest(file=file.name):
                text = file.read_text()
                first = re.search(r"^import isolate\b", text, re.M)
                self.assertTrue(first)
                loads = re.search(r"exec_module|^import coordinator_profile|^class ", text, re.M)
                self.assertLess(first.start(), loads.start())

    def test_the_shell_side_forgets_what_a_worker_lends(self):
        r = subprocess.run(["bash", "-c", "source tests/clean-env.sh; env"], cwd=ROOT, env=self.lent, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertNotRegex(r.stdout, r"(?m)^(AIDEX_COORDINATOR_|PERSONAL_COORDINATOR|CLAUDE|NO_CLAUDE_)")
        for file in ("run-all.sh", "test-mod.sh"):
            self.assertRegex((ROOT / "tests" / file).read_text(), r"(?m)^source tests/clean-env\.sh$")

    def test_the_environment_of_a_test(self):
        self.assertEqual(set(os.environ) - set(isolate.KEPT) - {"HOME", "__CF_USER_TEXT_ENCODING"}, set())
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), isolate.HOME)

    def refused(self, run):
        """Run directly or by a shell, which says 126 for a command that is there and may not be run."""
        with self.subTest(run=run):
            with self.assertRaises(PermissionError):
                subprocess.run(run, capture_output=True, timeout=30)
            r = subprocess.run(["/bin/sh", "-c", '"$@"', "sh", *run], capture_output=True, text=True, timeout=30)
            self.assertEqual((r.returncode, r.stdout), (126, ""), r.stderr)

    @unittest.skipUnless(sys.platform == "darwin", "the second layer is of macOS")
    def test_the_real_folders_are_out_of_reach_of_a_child_too(self):
        seen = [f for f in isolate.FOLDERS if os.path.basename(f) in os.listdir(os.path.dirname(f))]  # the parent still names them
        self.assertIn(f"{isolate.HOME}/.claude", seen)
        for name in (".claude", ".claude.json", ".claude-work", ".config", ".local", ".abduco", "Library/LaunchAgents", "Library/Application Support/command-center"):
            self.assertIn(f"{isolate.HOME}/{name}", isolate.FOLDERS)
        self.assertIn("/private/tmp/cc-socks", isolate.FOLDERS)
        for folder in seen:
            with self.subTest(folder=folder):
                with self.assertRaises(PermissionError):
                    os.lstat(folder)
                written = folder if folder.endswith(".json") else f"{folder}/written-by-a-test"
                with self.assertRaises(PermissionError):  # a name that is not there is only refused to who would create it
                    os.close(os.open(written, os.O_WRONLY | (0 if written == folder else os.O_CREAT | os.O_EXCL)))
                    if written != folder:  # the lock is broken: leave nothing behind
                        os.unlink(written)
                child = subprocess.run(["/bin/ls", folder], capture_output=True, text=True)
                self.assertEqual((child.returncode != 0, child.stdout), (True, ""))

    @unittest.skipUnless(sys.platform == "darwin", "the second layer is of macOS")
    def test_no_command_that_opens_something_can_be_run(self):
        """Every real command here only prints, so that a broken lock opens nothing."""
        for run in (["/bin/launchctl", "version"], ["/usr/bin/osascript", "-e", "1"], ["/usr/bin/open", "-h"]):
            self.refused(run)
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".decoy.") as folder:  # by its name, in no folder of the list
            for name in ("harmless", "abduco", "claude", "tmux"):
                file = pathlib.Path(folder, name)
                file.write_text("#!/bin/sh\necho ran\n")
                file.chmod(0o755)
                if name == "harmless":
                    self.assertEqual(subprocess.run([file], capture_output=True, text=True).stdout, "ran\n")
                else:
                    self.refused([str(file)])

    @unittest.skipUnless(sys.platform == "darwin", "the second layer is of macOS")
    def test_no_signal_leaves_the_run(self):
        """Signal 0 only asks whether a signal could be sent. The parent is who started this run, outside."""
        with self.assertRaises(PermissionError):
            os.kill(os.getppid(), 0)
        child = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        os.killpg(child.pid, signal.SIGKILL)
        self.assertEqual(child.wait(10), -signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
