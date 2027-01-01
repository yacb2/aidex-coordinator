#!/usr/bin/env python3
"""scripts/window.py with the window commands and the tiler replaced by scripts that write down how they were called."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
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
        for p in (mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp), "PATH": f"{self.tmp}/none:/usr/bin:/bin",
                                               "CLAUDE_CONFIG_DIR": str(self.tmp / "config")}),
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


class Show(Base):
    """What a pressed row does."""

    def setUp(self):
        super().setUp()
        self.command("focus")
        self.states, self.woken = [], []
        for p in (mock.patch.object(window.time, "sleep"), mock.patch.object(window, "WAKING", 0.5), mock.patch.object(window, "PAUSE", 0)):
            p.start()
            self.addCleanup(p.stop)

    def look(self, script, *args):
        if not self.states:
            return super().look(script, *args)
        s = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return s if s is None else {"sessions": [{"status": status, "window": where, "cwd": "/"} for status, where in s]}

    def show(self, *states, wakes=0):
        self.states = list(states)
        real = subprocess.run

        def run(argv, **more):
            if str(argv[2:3]).find("watch.py") < 0:
                return real(argv, **more)
            self.woken.append(argv[3:])
            return subprocess.CompletedProcess(argv, wakes)
        with mock.patch.object(window.subprocess, "run", run):
            return self.call("show", "AC-12 form")

    def test_one_with_a_window_comes_to_the_front(self):
        self.assertEqual(self.show([("busy", "ttys001")]), (0, ["focus AC-12 form"], ""))

    def test_one_with_no_window_gets_it_and_the_keyboard(self):
        self.tiler()
        code, log, _ = self.show([("idle", "none")])
        self.assertEqual((code, "attach AC-12 form" in log), (0, True))
        self.assertFalse([x for x in log if "hold" in x])

    def test_a_parked_one_is_woken_first(self):
        code, log, _ = self.show([("parked", "none")], [("waking", "none")], [], [("busy", "none")])
        self.assertEqual((code, log, self.woken), (0, ["attach AC-12 form"], [["wake", "AC-12 form"]]))

    def test_one_that_is_waking_is_not_woken_twice(self):
        self.assertEqual(self.show([("waking", "none")], [("busy", "none")])[:2], (0, ["attach AC-12 form"]))
        self.assertEqual(self.woken, [])

    def test_one_that_the_watcher_was_waking_at_that_moment_is_waited_for(self):
        code, log, _ = self.show([("parked", "none")], [("waking", "none")], [("busy", "none")], wakes=1)
        self.assertEqual((code, log), (0, ["attach AC-12 form"]))

    def test_a_second_press_opens_nothing(self):
        def attach(*args, **more):
            self.assertEqual(window.main(["show", "AC-12 form"]), 0)  # pressed again while the first is at work
            return 0
        with mock.patch.object(window, "bring", side_effect=attach) as bring:
            self.show([("waking", "none")])
            self.assertEqual(bring.call_count, 1)
        self.assertEqual(self.show([("idle", "none")])[1], ["attach AC-12 form"])  # and one after it works

    def test_what_stops_it_is_said_and_nothing_runs(self):
        for states, wakes, why in (([None], 0, "sweep failed"), ([[]], 0, "0 sessions"), ([[("idle", "none")] * 2], 0, "2 sessions"),
                                   ([[("parked", "none")]], 1, ""), ([[("waking", "none")]], 0, "not up after")):
            with self.subTest(why=why):
                code, log, err = self.show(*states, wakes=wakes)
                self.assertEqual((code, log), (1, []))
                self.assertIn(why, err)

    def test_without_the_command_it_says_where_the_window_is(self):
        (self.tmp / "win/focus.sh").unlink()
        code, log, err = self.show([("busy", "ttys001")])
        self.assertEqual((code, log), (1, []))
        self.assertIn("ttys001", err)

    def test_it_takes_one_name(self):
        for args in (["show"], ["show", "a", "b"], ["show", "--x"]):
            self.assertEqual(self.call(*args)[:2], (2, []))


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

    def test_one_in_a_terminal_that_is_left_out_is_never_touched(self):
        self.profile(leave_out_terminals=["zed"])
        for terminal, code in (("zed", 1), ("ghostty", 0)):
            self.looks["sweep.py"] = {"sessions": [{"status": "idle", "cwd": "/x", "window": terminal, "terminals": [terminal]}]}
            for args in (["close", "--keep"], ["detach"]):
                self.assertEqual(self.call(*args, "AC-12 form")[0], code, (terminal, args))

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
