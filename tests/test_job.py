#!/usr/bin/env python3
"""scripts/job.py against a throwaway home and a fake launchctl: no job of this machine is read or touched."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import plistlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("job", ROOT / "scripts/job.py")
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project, self.config = self.tmp / "acme", self.tmp / ".claude-acme"
        (self.project / ".context/profiles").mkdir(parents=True)
        self.agents = self.tmp / "Library/LaunchAgents"
        self.loaded, self.calls, self.refusals = set(), [], 0
        env = {"HOME": str(self.tmp), "PATH": "/bin", "CLAUDE_CONFIG_DIR": str(self.config), "CLAUDE_PROJECT_DIR": str(self.project)}
        for p in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(job, "run", self.launchctl),
                  mock.patch.object(job, "SLEEP", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        self.profile()

    def profile(self, **value):
        (self.project / ".context/profiles/coordinator.json").write_text(json.dumps(value))

    def launchctl(self, argv):
        self.calls.append(argv)
        self.assertEqual(argv[0], "launchctl")
        verb, target = argv[1], argv[2]
        if verb == "print":
            label = target.split("/")[-1]
            return (0, "\tpid = 4242\n", "") if label in self.loaded else (113, "", "Could not find service")
        if verb == "bootstrap":
            if self.refusals:
                self.refusals -= 1
                return 5, "", "Bootstrap failed: 5: Input/output error"
            self.loaded.add(plistlib.loads(pathlib.Path(argv[3]).read_bytes())["Label"])
        if verb == "bootout":
            self.loaded.discard(target.split("/")[-1])
        return 0, "", ""

    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = job.main(list(args))
        return code, out.getvalue()

    def plist(self, label):
        return plistlib.loads((self.agents / f"{label}.plist").read_bytes())


class Install(Base):
    label = "com.aidex-coordinator.park-watch.claude-acme"

    def test_one_job_for_the_account(self):
        code, out = self.main("install")
        self.assertEqual((code, self.loaded), (0, {self.label}), out)
        folder = str(self.config / "tmp/coordinator-parked")
        self.assertEqual(self.plist(self.label), {
            "Label": self.label, "ProgramArguments": [sys.executable, "-I", str(ROOT / "scripts/watch.py"), "--folder", folder, "run"],
            "KeepAlive": True, "RunAtLoad": True, "StandardErrorPath": folder + "/watch.err",
            "EnvironmentVariables": {"HOME": str(self.tmp), "PATH": "/bin", "CLAUDE_CONFIG_DIR": str(self.config)}})
        self.assertTrue((self.config / "tmp/coordinator-parked").is_dir())
        self.assertIn(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(self.agents / f"{self.label}.plist")], self.calls)

    def test_the_watcher_takes_the_call_that_the_job_writes(self):
        self.main("install")
        python, isolated, script, *args = self.plist(self.label)["ProgramArguments"]
        passes, out = [], io.StringIO()

        class Stop(Exception):
            pass

        def sleep(seconds):
            raise Stop

        with mock.patch.object(job.watch.Watcher, "once", lambda watcher: passes.append(watcher.folder)), \
                mock.patch.object(job.watch, "SLEEP", sleep), contextlib.redirect_stderr(out):
            try:
                self.fail(f"the watcher ended with {job.watch.main(args)} on {args}")
            except Stop:
                pass
        self.assertEqual(passes, [self.config / "tmp/coordinator-parked"])

    def test_a_folder_of_its_own_is_in_the_label(self):
        folder = str(self.project / "lab records")
        self.profile(parked_folder=folder)
        label = f"{self.label}.lab-records-{hashlib.sha1(folder.encode()).hexdigest()[:6]}"
        self.assertEqual(self.main("install")[0], 0)
        self.assertEqual(self.loaded, {label})
        self.assertEqual(self.plist(label)["ProgramArguments"][-2], folder)

    def test_without_a_config_variable(self):
        del os.environ["CLAUDE_CONFIG_DIR"]
        self.assertEqual(self.main("install")[0], 0)
        self.assertNotIn("CLAUDE_CONFIG_DIR", self.plist("com.aidex-coordinator.park-watch.claude")["EnvironmentVariables"])

    def test_over_a_loaded_one_it_replaces_it(self):
        self.main("install")
        self.calls.clear()
        self.refusals = 1  # launchd is still taking the old one down
        self.assertEqual(self.main("install")[0], 0)
        self.assertEqual([c[1] for c in self.calls], ["print", "bootout", "bootstrap", "bootstrap"])
        self.assertEqual(self.loaded, {self.label})

    def test_a_reload_that_fails_keeps_the_file_and_says_that_nothing_runs(self):
        self.main("install")
        self.refusals = 99
        code, out = self.main("install")
        self.assertEqual((code, self.loaded, self.plist(self.label)["Label"]), (1, set(), self.label))
        self.assertIn("Input/output error", out)
        self.assertIn("no watcher runs now", out)

    def test_a_print_that_fails_is_not_an_absent_job(self):
        real = self.launchctl
        with mock.patch.object(job, "run", lambda argv: (1, "", "not permitted") if argv[1] == "print" else real(argv)):
            for word in ("install", "uninstall", "status"):
                code, out = self.main(word)
                self.assertEqual(code, 1, word)
                self.assertIn("not permitted", out)
        self.assertEqual((self.calls, self.agents.exists(), (self.config / "tmp").exists()), ([], False, False))

    def test_status_says_what_the_file_of_this_computer_replaces(self):
        self.assertNotIn("coordinator.local.json", self.main("status")[1])
        local = self.project / ".context/profiles/coordinator.local.json"
        local.write_text(json.dumps({"worker_env": {"TOKEN": "hidden"}, "tiler_space": ""}))
        code, out = self.main("status")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{local} replaces: tiler_space, worker_env", out)
        self.assertNotIn("hidden", out)

    def test_not_where_another_watcher_works(self):
        folder = self.config / "tmp/coordinator-parked"
        folder.mkdir(parents=True)
        (folder / ".watch.lock").mkdir()
        code, out = self.main("install")
        self.assertEqual((code, self.calls, self.agents.exists()), (1, [], False))
        self.assertIn("another watcher works in", out)
        (folder / "watch.flock").touch()
        self.assertEqual(self.main("install")[0], 0)

    def test_not_from_the_cache_of_a_version(self):
        for path, code in [("/h/.claude/plugins/cache/m/p/1.0.0/scripts", 1), ("/h/plugins/x/cache/scripts", 0), ("/h/cache/plugins/s", 0)]:
            with self.subTest(path), mock.patch.object(job, "HERE", pathlib.Path(path)):
                self.assertEqual(self.main("install")[0], code)

    def test_no_profile_no_job(self):
        (self.project / ".context/profiles/coordinator.json").unlink()
        for word in ("install", "uninstall", "status"):
            self.assertEqual(self.main(word)[0], 1)
        self.assertEqual(self.calls, [])

    def test_wrong_calls(self):
        for args in ([], ["start"], ["install", "x"], ["Install"]):
            self.assertEqual(self.main(*args)[0], 2)


class Others(Base):
    label = Install.label

    def test_uninstall_removes_its_own_alone_and_no_record(self):
        self.main("install")
        other = self.agents / "com.aidex-coordinator.park-watch.claude.plist"
        other.write_text("x")
        self.loaded.add("com.aidex-coordinator.park-watch.claude")
        record = self.config / "tmp/coordinator-parked/s1.json"
        record.write_text("{}")
        self.assertEqual(self.main("uninstall")[0], 0)
        self.assertEqual((self.loaded, list(self.agents.iterdir())), ({"com.aidex-coordinator.park-watch.claude"}, [other]))
        self.assertTrue(record.exists())
        self.assertEqual(self.main("uninstall")[0], 0, "nothing to remove is no failure")

    def test_a_bootout_that_complains_and_unloads_is_no_failure(self):
        self.main("install")
        real = self.launchctl

        def complains(argv):
            done = real(argv)
            return (3, "", "no such process") if argv[1] == "bootout" else done
        with mock.patch.object(job, "run", complains):
            self.assertEqual(self.main("uninstall")[0], 0)
        self.assertEqual(list(self.agents.iterdir()), [])

    def test_an_uninstall_that_fails_keeps_the_file(self):
        self.main("install")
        real = self.launchctl
        with mock.patch.object(job, "run", lambda argv: (1, "", "denied") if argv[1] == "bootout" else real(argv)):
            code, out = self.main("uninstall")
        self.assertEqual((code, (self.agents / f"{self.label}.plist").exists()), (1, True))
        self.assertIn("denied", out)

    def test_status(self):
        code, out = self.main("status")
        self.assertEqual(code, 0)
        self.assertIn("not loaded", out)
        self.main("install")
        (self.config / "tmp/coordinator-parked/watch.log").write_text("".join(f"line {n}\n" for n in range(9)))
        code, out = self.main("status")
        self.assertIn("loaded, pid 4242", out)
        self.assertEqual([x.strip() for x in out.splitlines() if "line " in x], [f"line {n}" for n in range(4, 9)])


if __name__ == "__main__":
    unittest.main()
