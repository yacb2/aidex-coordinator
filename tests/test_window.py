#!/usr/bin/env python3
"""scripts/window.py with the window commands and the tiler replaced by scripts that write down how they were called."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("window", ROOT / "scripts/window.py")
window = importlib.util.module_from_spec(spec)
spec.loader.exec_module(window)

TATAMI = """#!/bin/sh
echo "tatami $*" >> "{log}"
case $1 in
  windows) cat "{tmp}/windows" ;;
  tile) exit {tile} ;;
esac
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.log = self.tmp / "log"
        for d in (".context/profiles", "win", "bin", "none"):
            (self.tmp / d).mkdir(parents=True)
        for verb in window.VERBS:
            self.command(verb)
        (self.tmp / "windows").write_text("")
        for p in (mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp), "PATH": f"{self.tmp}/none:/usr/bin:/bin"}),
                  mock.patch.object(window, "WAIT", 0.3), mock.patch.object(window, "look", self.look)):
            p.start()
            self.addCleanup(p.stop)
        self.asked = []
        self.looks = {"sweep.py": {"sessions": [{"status": "idle", "cwd": str(self.tmp / "web")}]}, "turns.py": {"rows": [], "unavailable": []}}
        self.profile()

    def look(self, script, *args):
        self.asked.append((script, *args))
        return self.looks[script]

    def command(self, verb, body=""):
        (self.tmp / f"win/{verb}.sh").write_text(f'echo "{verb} $*" >> "{self.log}"\n{body}\n')

    def tiler(self, tile=0):
        path = self.tmp / "bin/tatami"
        path.write_text(TATAMI.format(log=self.log, tmp=self.tmp, tile=tile))
        path.chmod(0o755)
        os.environ["PATH"] = f"{self.tmp}/bin:/usr/bin:/bin"

    def profile(self, **value):
        value = {"window_commands": "win", "tiler_space": "home", "project_roots": ["."], **value}
        (self.tmp / ".context/profiles/coordinator.json").write_text(json.dumps(value))

    def call(self, *args):
        self.log.write_text("")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = window.main(list(args))
        return code, self.log.read_text().splitlines(), err.getvalue()


class SilentTiler(Base):
    """A tiler that waits for a permission nobody gives: the window command runs all the same, and the call comes back."""

    def silent(self, verb):
        self.tiler()
        path = self.tmp / "bin/tatami"
        path.write_text(path.read_text().replace("case $1 in", f"case $1 in\n  {verb}) exec sleep 20 ;;", 1))
        self.patch_limit = mock.patch.object(window, "TILER_LIMIT", 2)  # time enough for a loaded machine to start it
        self.patch_limit.start()
        self.addCleanup(self.patch_limit.stop)

    def test_each_call_of_it(self):
        for verb in ("windows", "hold", "tile"):
            with self.subTest(verb=verb):
                self.silent(verb)
                start = time.monotonic()
                code, log, err = self.call("attach", "AC-12 form")
                self.assertLess(time.monotonic() - start, 15)
                self.assertEqual((code, log.count("attach AC-12 form")), (0, 1))
                self.assertEqual("the tiler failed" in err, verb != "hold", err)

    def test_one_that_does_not_list_is_not_asked_again(self):
        self.silent("windows")
        self.assertEqual(self.call("attach", "AC-12 form")[1], ["tatami windows", "attach AC-12 form"])


class Commands(Base):
    def test_without_the_tiler_only_the_command_runs(self):
        self.assertEqual(self.call("open", "--env", "A=b c", "/x", "AC-12 form", "do it"), (0, ["open --env A=b c /x AC-12 form do it"], ""))
        self.command("attach", "exit 3")
        self.assertEqual(self.call("attach", "AC-12 form")[0], 3)

    def test_with_the_tiler_a_new_window_is_tiled_by_its_id(self):
        self.tiler()
        (self.tmp / "windows").write_text("f\tGhostty\t7\tx\ty\thome\tt\n")
        self.command("attach", f'printf "f\\tGhostty\\t9\\tx\\ty\\thome\\tt\\nf\\tGhostty\\t8\\tx\\ty\\twork\\tt\\n" >> "{self.tmp}/windows"')
        code, log, _ = self.call("attach", "AC-12 form")
        self.assertEqual((code, log), (0, ["tatami windows", "tatami hold 8", "attach AC-12 form", "tatami windows", "tatami tile home 9"]))
        self.command("open", "exit 1")
        started = time.monotonic()
        with mock.patch.object(window, "WAIT", 60):
            code, log, _ = self.call("open", "/x", "AC-13")
        self.assertEqual((code, log[1]), (1, "tatami hold 8"))
        self.assertLess(time.monotonic() - started, 30, "a command that failed opens no window to wait for")

    def test_a_window_that_shows_up_late_is_tiled(self):
        self.tiler()
        self.command("attach", f'(sleep 0.4; printf "f\\tGhostty\\t9\\tx\\ty\\thome\\tt\\n" > "{self.tmp}/windows") >/dev/null 2>&1 &')
        with mock.patch.object(window, "WAIT", 5):
            self.assertEqual(self.call("attach", "AC-12 form")[1][-1], "tatami tile home 9")

    def test_the_tiler_is_not_used_without_a_space(self):
        self.tiler()
        self.profile(tiler_space="")
        self.assertEqual(self.call("attach", "AC-12 form")[1], ["attach AC-12 form"])

    def test_a_tiler_that_fails_does_not_change_the_result(self):
        self.tiler(tile=4)
        code, log, err = self.call("close", "AC-12 form")
        self.assertEqual((code, log[-1]), (0, "tatami tile home"))
        self.assertIn("the tiler failed", err)
        self.assertNotIn("tatami hold 8", log)

    def test_nothing_runs_on_a_wrong_call_or_profile(self):
        for args, code in [((), 2), (("kill", "x"), 2), (("Close", "x"), 2), (("close",), 2), (("detach", "--keep"), 2)]:
            with self.subTest(args=args):
                self.assertEqual(self.call(*args)[:2], (code, []))
        self.profile(window_commands="")
        code, log, err = self.call("attach", "x")
        self.assertEqual((code, log), (1, []))
        self.assertIn("by hand", err)
        self.profile(tiler=1)
        self.assertEqual(self.call("attach", "x")[:2], (1, []))


class Refused(Base):
    def test_who_can_be_closed_or_detached(self):
        for status, close, detach in [("idle", 0, 0), ("shell", 1, 0), ("busy", 1, 1), ("waiting", 1, 1), ("parked", 1, 1), ("?", 1, 1)]:
            for verb, code in (("close", close), ("detach", detach)):
                with self.subTest(status=status, verb=verb):
                    self.looks["sweep.py"] = {"sessions": [{"status": status, "cwd": "/x"}]}
                    self.assertEqual(self.call(verb, "AC-12 form")[:2], (code, [] if code else [f"{verb} AC-12 form"]))

    def test_an_unclear_session_is_not_closed(self):
        for sweep in (None, {"sessions": []}, {"sessions": [{"status": "idle", "cwd": "/x"}] * 2}):
            with self.subTest(sweep=sweep):
                self.looks["sweep.py"] = sweep
                self.assertEqual(self.call("close", "AC-12 form")[:2], (1, []))

    def test_what_it_holds_stops_a_close(self):
        self.looks["turns.py"] = {"rows": [{"resource": ":3000", "holder": "AC-1 x"}, {"resource": "docker db", "holder": "AC-12 form (by folder)"}],
                                  "unavailable": []}
        code, log, err = self.call("close", "AC-12 form")
        self.assertEqual((code, log), (1, []))
        self.assertIn("it holds docker db.", err)
        self.assertEqual(self.call("detach", "AC-12 form"), (0, ["detach AC-12 form"], ""))
        self.assertEqual(self.asked[-1][0], "sweep.py", "a detached session keeps what it holds")
        self.assertEqual(self.call("close", "--keep", "AC-12 form")[:2], (0, ["close AC-12 form"]))
        self.assertEqual(self.call("close", "--dry-run", "AC-12 form")[0], 1)
        self.assertEqual(self.asked[-2:], [("sweep.py", "AC-12 form"), ("turns.py",)])

    def test_only_the_session_that_was_checked_reaches_the_command(self):
        for rest in (["AC-1 busy", "AC-12 form"], ["--force", "AC-12 form"], ["AC-12 form", "--force"], ["--", "AC-1 busy", "AC-12 form"], ["-f", "x"]):
            for verb in ("close", "detach"):
                with self.subTest(verb=verb, rest=rest):
                    self.assertEqual(self.call(verb, *rest)[:2], (2, []))
        self.assertEqual(self.call("detach", "--dry-run", "AC-12 form")[:2], (0, ["detach --dry-run AC-12 form"]))

    def test_what_nobody_is_known_to_hold_is_said(self):
        web = str(self.tmp / "web")
        self.looks["turns.py"] = {"unavailable": [], "rows": [
            {"resource": r, "holder": h, "orphan": o, "cwd": c} for r, h, o, c in [
                ("docker db", "ORPHAN (no session of this account matches the folder)", True, web + "/api"),
                ("docker far", "ORPHAN (no session of this account matches the folder)", True, str(self.tmp / "website")),
                (":3000", "AC-1", False, web), ("simulator Phone", "unknown (nothing listens on :8081)", False, "")]]}
        code, log, err = self.call("close", "login form")
        self.assertEqual((code, log), (0, ["close login form"]))
        self.assertIn("holder unknown, maybe its own: docker db; simulator Phone\n", err)
        self.assertEqual(self.call("detach", "AC-12 form")[:2], (0, ["detach AC-12 form"]))

    def test_a_holder_text_names_only_the_very_session(self):
        for holder, held in [("AC-1", True), ("AC-1 (by folder)", True), ("AC-2, AC-1 (by folder, ambiguous: 2 folders for ac-1)", True),
                             ("AC-2 (by folder, also named: AC-1)", True), ("AC-1 / shared stack (never stop)", True), ("shared / AC-1", True),
                             ("Metro :8081 held by AC-1", True), ("unknown (2 listeners on :8081: held by AC-1; ORPHAN pid 7)", True),
                             ("AC-1 form", False), ("AC-1 (2)", False), ("AC-12", False), ("XAC-1", False), ("ac-1", False), ("", False)]:
            with self.subTest(holder=holder):
                self.assertEqual(window.names(holder, "AC-1"), held)

    def test_turns_that_cannot_be_read(self):
        self.looks["turns.py"] = None
        self.assertEqual(self.call("close", "AC-12 form")[:2], (1, []))
        self.profile(project_roots=[])
        code, _, err = self.call("close", "AC-12 form")
        self.assertEqual(code, 0)
        self.assertIn("not looked at for what it holds: the profile names no ports or project_roots", err)
        self.profile()
        self.looks["turns.py"] = {"rows": [], "unavailable": ["docker"]}
        code, _, err = self.call("close", "AC-12 form")
        self.assertEqual(code, 0)
        self.assertIn("not looked at for what it holds: docker", err)
        for source in ("claude agents", "ps"):
            self.looks["turns.py"] = {"rows": [], "unavailable": ["docker", source]}
            self.assertEqual(self.call("close", "AC-12 form")[:2], (1, []), source)


class Look(unittest.TestCase):
    def test_a_script_that_prints_no_json_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(window, "HERE", pathlib.Path(tmp)):
            (pathlib.Path(tmp) / "a.py").write_text("import json, sys; print(json.dumps(sys.argv[1:]))")
            (pathlib.Path(tmp) / "b.py").write_text("print('sweep: no profile')")
            self.assertEqual(window.look("a.py", "x"), ["--json", "x"])
            self.assertIsNone(window.look("b.py"))


if __name__ == "__main__":
    unittest.main()
