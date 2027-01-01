#!/usr/bin/env python3
"""scripts/panel.py: who a session is, what the pane reads, where a report goes. ps and the other scripts are answered by the test."""
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("panel", ROOT / "scripts/panel.py")
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)

START = "Mon Jan  5 10:00:00 2026"
MARKER = "AIDEX_COORDINATOR_WORKER"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project, self.config = self.tmp / "acme", self.tmp / "config"
        for d in (self.project / ".context/profiles", self.config / "sessions"):
            d.mkdir(parents=True)
        self.alive = {}
        env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.project), "CLAUDE_CONFIG_DIR": str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(MARKER, None)
        p = mock.patch.object(panel.turns, "processes", lambda run: (True, self.alive))
        p.start()
        self.addCleanup(p.stop)
        self.profile()

    def profile(self, **value):
        (self.project / ".context/profiles/coordinator.json").write_text(json.dumps(value))

    def session(self, pid, sid, name, source="user", alive=True, cwd=None):
        (self.config / f"sessions/{pid}.json").write_text(json.dumps(
            {"pid": pid, "sessionId": sid, "name": name, "nameSource": source, "procStart": START, "cwd": str(cwd or self.project)}))
        if alive:
            self.alive[pid] = (1, " ".join(START.split()), "claude", "claude")

    def call(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(panel.main(list(args)), code)
        return json.loads(out.getvalue()) if out.getvalue() else None


class Who(Base):
    def test_kinds(self):
        self.session(11, "c", "coordinator (2)")
        self.session(12, "w", "shop#40")
        self.session(13, "n", "AC-12")
        self.session(14, "auto", "made up", source="auto")
        self.assertEqual(self.call("who", "c")["kind"], "coordinator")
        self.assertEqual(self.call("who", "n")["kind"], "named")
        for sid in ("auto", "missing"):
            self.assertEqual(self.call("who", sid)["kind"], "none", sid)
        with mock.patch.dict(os.environ, {MARKER: "1"}):
            found = self.call("who", "w")
            self.assertEqual((found["kind"], found["name"]), ("worker", "shop#40"))
            self.assertEqual(self.call("who", "auto")["kind"], "none")

    def test_no_profile_or_a_wrong_one_is_none(self):
        self.session(11, "c", "coordinator")
        for text in ("{not json", '{"unknown": 1}', None):
            path = self.project / ".context/profiles/coordinator.json"
            path.unlink() if text is None else path.write_text(text)
            self.assertEqual(self.call("who", "c")["kind"], "none", text)

    def test_a_number_used_again_by_another_process_is_not_the_session(self):
        self.session(11, "c", "coordinator")
        self.alive[11] = (1, "Tue Jan 6 11:00:00 2026", "claude", "claude")
        self.assertEqual(self.call("who", "c")["kind"], "none")

    def test_the_coordinator_is_the_live_one_with_the_highest_number(self):
        self.session(11, "a", "coordinator")
        self.session(12, "b", "Coordinator (2)")
        self.session(13, "d", "coordinator (9)", alive=False)
        self.session(14, "e", "coordinator of shop")
        self.session(15, "w", "robin")
        self.assertEqual(self.call("who", "w")["coordinator"], "Coordinator (2)")
        self.alive.clear()
        self.session(15, "w", "robin")
        self.assertEqual(self.call("who", "w")["coordinator"], "")

    def test_event_names_come_from_the_folders_and_the_profile(self):
        self.session(11, "c", "coordinator")
        own = self.project / ".context/profiles/coordinator/events/coordinator"
        own.mkdir(parents=True)
        (own / "SHIPPED.md").write_text("x")
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        events = self.call("who", "c")["events"]
        for name in (f.stem for f in (ROOT / "events/coordinator").glob("*.md")):
            self.assertEqual(events[name], name)
        self.assertEqual((events["NEEDS-ROBIN"], events["SHIPPED"]), ("NEEDS-OWNER", "SHIPPED"))
        self.assertNotIn("WAKE", events)

    def test_todo_and_tags(self):
        self.session(11, "c", "coordinator")
        found = self.call("who", "c")
        self.assertEqual((found["todo"], found["tags"]), (False, ""))
        (self.project / "win").mkdir()
        self.profile(todo_command=["todo"], window_commands="win")
        found = self.call("who", "c")
        self.assertEqual((found["todo"], found["tags"]), (True, ""))
        (self.project / "win/tags.sh").write_text("")
        self.assertEqual(self.call("who", "c")["tags"], str(self.project / "win/tags.sh"))


class Inbox(Base):
    def test_it_is_off_unless_the_profile_says_true(self):
        self.session(11, "c", "coordinator")
        self.assertEqual(self.call("who", "c")["inbox"], "")
        self.profile(inbox=False)
        self.assertEqual(self.call("who", "c")["inbox"], "")
        self.profile(inbox=True)
        self.assertTrue(self.call("who", "c")["inbox"].endswith("/tmp/coordinator-inbox"))
        self.profile(inbox="yes")
        self.assertEqual(self.call("who", "c")["kind"], "none")


class WhichCoordinator(Base):
    """Two projects of one account may use the same coordinator name."""

    def found(self):
        self.session(99, "w", "robin")
        got = self.call("who", "w")
        return got["coordinator"], got["coordinatorWhy"]

    def test_the_one_of_this_project_wins_over_a_higher_number_elsewhere(self):
        self.session(11, "a", "coordinator")
        self.session(12, "b", "coordinator (5)", cwd=self.tmp / "shop")
        self.assertEqual(self.found(), ("coordinator", ""))

    def test_one_under_the_project_roots_counts_as_of_this_project(self):
        (self.tmp / "roots/web").mkdir(parents=True)
        self.profile(project_roots=[str(self.tmp / "roots")])
        self.session(11, "a", "coordinator", cwd=self.tmp / "roots/web")
        self.session(12, "b", "coordinator (5)", cwd=self.tmp / "shop")
        self.assertEqual(self.found()[0], "coordinator")

    def test_the_project_folder_wins_over_one_under_its_roots(self):
        self.profile(project_roots=[str(self.tmp)])
        self.session(11, "a", "coordinator")
        self.session(12, "b", "coordinator (5)", cwd=self.tmp / "shop")
        self.assertEqual(self.found()[0], "coordinator")

    def test_a_name_that_another_session_has_too_is_told_apart_by_its_id(self):
        self.session(11, "a", "coordinator")
        self.session(99, "w", "robin")
        self.assertEqual(self.call("who", "w")["coordinatorId"], "")
        self.session(12, "b", "coordinator", cwd=self.tmp / "shop")
        self.assertEqual(self.call("who", "w")["coordinatorId"], "a")

    def test_elsewhere_is_valid_only_from_one_folder(self):
        self.session(11, "a", "coordinator", cwd=self.tmp / "desk")
        self.session(12, "b", "coordinator (2)", cwd=self.tmp / "desk")
        self.assertEqual(self.found(), ("coordinator (2)", ""))
        self.session(13, "c", "coordinator (9)", cwd=self.tmp / "shop")
        name, why = self.found()
        self.assertEqual(name, "")
        self.assertIn("more than one folder", why)

    def test_an_address_of_another_folders_coordinator_goes_to_this_projects(self):
        self.session(11, "a", "coordinator (9)", cwd=self.tmp / "shop")
        self.session(12, "b", "coordinator")
        for to in ("uds:/tmp/cc/11.sock", "a", "coordinator (9)"):
            self.assertEqual(self.call("address", to, "DONE"), {"to": "coordinator", "coordinator": True}, to)

    def test_with_none_of_this_project_the_address_of_one_elsewhere_stays(self):
        self.session(11, "a", "coordinator", cwd=self.tmp / "desk")
        self.assertEqual(self.call("address", "uds:/tmp/cc/11.sock", "DONE"), {"to": "uds:/tmp/cc/11.sock", "coordinator": True})

    def test_what_cannot_be_read_is_an_error_and_not_an_unnamed_session(self):
        self.session(11, "a", "coordinator")
        with mock.patch.object(panel.turns, "processes", lambda run: (False, {})):
            self.assertIn("error", self.call("who", "a"))
            self.assertIn("error", self.call("address", "coordinator", "DONE", code=1))
        (self.config / "sessions/12.json").write_text("{half")
        self.alive[12] = (1, "x", "/usr/local/bin/claude", "claude")
        self.assertIn("error", self.call("who", "a"))
        self.alive[12] = (1, "x", "vim", "vim")
        self.assertEqual(self.call("who", "a")["kind"], "coordinator", "the file of a process that is no claude")


class Address(Base):
    def setUp(self):
        super().setUp()
        self.session(11, "old", "coordinator")
        self.session(12, "new", "coordinator (2)")
        self.session(13, "w", "robin")

    def test_where_a_report_goes(self):
        table = [
            (("coordinator (2)", "DONE"), ("coordinator (2)", True)),
            (("coordinator", "DONE"), ("coordinator (2)", True)),
            (("uds:/tmp/cc/11.sock", "DONE"), ("coordinator (2)", True)),
            (("old", "DONE"), ("coordinator (2)", True)),
            (("uds:/tmp/cc/12.sock", "DONE"), ("uds:/tmp/cc/12.sock", True)),
            (("uds:/tmp/cc/99.sock", "DONE"), ("coordinator (2)", True)),
            (("uds:/tmp/cc/99.sock", "FOUND"), ("uds:/tmp/cc/99.sock", False)),
            (("uds:/tmp/cc/13.sock", "DONE"), ("uds:/tmp/cc/13.sock", False)),
            (("shop#40", "FOUND"), ("shop#40", False)),
        ]
        for (to, event), (want, is_coordinator) in table:
            got = self.call("address", to, event)
            self.assertEqual((got["to"], got["coordinator"]), (want, is_coordinator), (to, event))

    def test_a_name_nobody_has_any_more_goes_to_the_current_one(self):
        self.assertEqual(self.call("address", "coordinator (1)", "DONE"), {"to": "coordinator (2)", "coordinator": True})

    def test_with_no_live_coordinator_nothing_is_readdressed(self):
        self.alive.clear()
        self.assertEqual(self.call("address", "coordinator", "DONE"), {"to": "coordinator", "coordinator": True})
        self.assertEqual(self.call("address", "uds:/tmp/cc/99.sock", "DONE"), {"to": "uds:/tmp/cc/99.sock", "coordinator": False})


def swept(name, **more):
    return {"name": name, "status": "idle", "waitingFor": None, "updatedAt": 6000, "text": "Done.", "textAt": 5000, "report": None,
            "before": None, "ownerAt": None, "ownerText": None, "partial": False, "window": "ghostty", "questions": {}, "id": name, **more}


class Data(Base):
    def setUp(self):
        super().setUp()
        self.answers = {"sweep.py": (0, json.dumps({"sessions": [], "detached": [], "unreadable": []})),
                        "day.py": (0, json.dumps({"groups": {"owner": []}, "unavailable": []}))}
        self.ran = []
        p = mock.patch.object(panel, "run_script", self.run_script)
        p.start()
        self.addCleanup(p.stop)

    def run_script(self, script):
        self.ran.append(script)
        return (*self.answers[script], "")[:3]

    def test_the_sessions_carry_what_day_says_they_wait_on(self):
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        rows = [swept("shop#40", before={"event": "NEEDS-OWNER", "body": "a go", "at": 100},
                      report={"event": "UPDATE", "body": "rebased", "at": 200}),
                swept("AC-12", status="parked", waitsOn=["pr acme/shop#1"], report={"event": "POSTED", "body": "up", "at": 300})]
        self.answers["sweep.py"] = (0, json.dumps({"sessions": rows, "detached": ["x"], "unreadable": [7]}))
        got = self.call("data", "sessions")
        self.assertEqual(self.ran, ["sweep.py"])
        first, second = got["sweep"]["sessions"]
        self.assertEqual(first["asks"], [{"group": "owner", "at": 100, "text": "NEEDS-ROBIN: a go"}])
        self.assertEqual([a["group"] for a in second["asks"]], ["others"])
        self.assertEqual((got["sweep"]["detached"], got["sweep"]["unreadable"]), (["x"], [7]))
        self.assertNotIn("day", got)

    def test_the_sweep_carries_the_questions_with_the_projects_word(self):
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        questions = {"NEEDS-OWNER": {"event": "NEEDS-OWNER", "body": "a go", "at": 100}}
        rows = [swept("a", questions=questions, id="s1")]
        self.answers["sweep.py"] = (0, json.dumps({"sessions": rows, "detached": [], "unreadable": []}))
        got = self.call("data", "sessions")["sweep"]["sessions"][0]
        self.assertEqual(got["questions"], [{"event": "NEEDS-OWNER", "label": "NEEDS-ROBIN", "body": "a go", "at": 100}])
        self.assertEqual(got["id"], "s1")

    def test_sessions_in_a_terminal_that_is_left_out_are_only_named(self):
        rows = [swept("a"), swept("mine", terminals=["zed"]), swept("b", window="none"), swept("twin"), swept("twin", terminals=["zed"], id="t2"), swept("both", terminals=["ghostty", "zed"])]
        self.answers["sweep.py"] = (0, json.dumps({"sessions": rows, "detached": ["b"], "unreadable": []}))
        got = self.call("data", "sessions")["sweep"]
        self.assertEqual((len(got["sessions"]), got["leftOut"]), (6, []))
        self.profile(leave_out_terminals=["zed"])
        got = self.call("data", "sessions")["sweep"]
        self.assertEqual(([s["name"] for s in got["sessions"]], got["leftOut"]), (["a", "b", "twin", "both"], ["mine", "twin"]))

    def test_the_sweep_carries_what_could_not_be_read(self):
        self.answers["sweep.py"] = (0, json.dumps({"sessions": [swept("a", partial=True)], "detached": [], "unreadable": []}))
        self.assertIs(self.call("data", "sessions")["sweep"]["sessions"][0]["partial"], True)

    def test_the_days_own_shape_gives_only_what_no_session_carries(self):
        owner = [{"where": "shop#40", "at": 1, "url": "", "text": "a session"},
                 {"where": "shop#4", "at": 2, "url": "https://example.test/4", "text": "a change"},
                 {"where": "tracker", "at": None, "url": "", "text": '"a line"'}]
        self.answers["day.py"] = (0, json.dumps({"groups": {"owner": owner}, "unavailable": ["GitHub: down"]}))
        got = self.call("data", "day")["day"]
        self.assertEqual(self.ran, ["day.py"])
        self.assertEqual(got, {"rows": owner[1:], "unavailable": ["GitHub: down"]})

    def test_what_a_day_command_prints(self):
        app = {"at": "2026-01-05T10:00:00Z", "classes": [{"id": "quick", "rows": [{"text": "a"}]}]}
        for out, want in ((json.dumps(app), {"app": app}),
                          ("Waits on you: 1\n- a thing\n", {"lines": ["Waits on you: 1", "- a thing"]}),
                          (json.dumps({"classes": "no"}), {"lines": ['{"classes": "no"}']}),
                          (json.dumps(["a"]), {"lines": ['["a"]']})):
            self.answers["day.py"] = (0, out)
            self.assertEqual(self.call("data", "day")["day"], want, out)

    def test_each_source_has_its_own_error(self):
        self.answers["sweep.py"] = (1, "sweep: unavailable: ps\n")
        self.answers["day.py"] = (1, "", "day: no profile\n")
        got = self.call("data")
        self.assertEqual(got["sweep"], {"error": "sweep: unavailable: ps"})
        self.assertEqual(got["day"], {"error": "day: no profile"})

    def test_an_answer_that_cannot_be_read_is_an_error_not_an_empty_day(self):
        self.answers["sweep.py"] = (0, "not json")
        self.answers["day.py"] = (0, "")
        got = self.call("data")
        self.assertIn("error", got["sweep"])
        self.assertIn("error", got["day"])


class Status(Base):
    def command(self, body):
        self.profile(status_command=["sh", "-c", body, "status"])

    def status(self):
        return self.call("data", "status")["status"]

    def test_who_says_whether_the_profile_has_one(self):
        self.session(11, "c", "coordinator")
        self.assertIs(self.call("who", "c")["status"], False)
        self.assertIs(self.call("who", "c")["rows"], False)
        self.profile(pane_sessions="rows")
        self.assertIs(self.call("who", "c")["rows"], True)
        self.command("true")
        self.assertIs(self.call("who", "c")["status"], True)

    def test_what_it_prints_is_passed_on_from_the_project_folder(self):
        self.command('printf \'{"title": "TODAY", "rows": [], "dir": "%s", "args": "%s"}\' "$PWD" "$#"')
        self.assertEqual(self.status(), {"title": "TODAY", "rows": [], "dir": str(self.project), "args": "0"})

    def test_only_its_own_part_runs_it(self):
        ran = self.tmp / "ran"
        self.command(f"echo x >> '{ran}'; echo '{{}}'")
        with mock.patch.object(panel, "run_script", lambda script: (1, "", "off")):
            for part in ([], ["sessions"], ["day"]):
                self.assertNotIn("status", self.call("data", *part))
        self.assertFalse(ran.exists())
        self.assertEqual(self.status(), {})
        self.assertTrue(ran.exists())

    def test_what_cannot_be_read_says_why(self):
        for body, why in (('echo \'{"error": "no token"}\'; exit 1', "no token"), ('echo \'{"error": "no token"}\'', "no token"),
                          ('echo \'{"rows": []}\'; echo boom >&2; exit 3', "boom"), ("exit 3", "status_command ended with 3"),
                          ("echo not json", "status_command printed no JSON object"), ("echo '[1]'", "status_command printed no JSON object"),
                          ("true", "status_command printed no JSON object")):
            self.command(body)
            self.assertEqual(self.status(), {"error": why}, body)
        self.profile(status_command=[str(self.tmp / "nowhere")])
        self.assertIn("nowhere", self.status()["error"])
        self.profile()
        self.assertEqual(self.status(), {"error": "the profile names no status_command"})

    def test_at_the_limit_every_process_of_it_is_ended(self):
        self.assertEqual(panel.STATUS_TIMEOUT, 60)
        pid = self.tmp / "pid"
        self.command(f"sleep 60 & echo $! > '{pid}'; wait")
        with mock.patch.object(panel, "STATUS_TIMEOUT", 3):
            self.assertEqual(self.status(), {"error": "status_command did not end in 3 s"})
        child = int(pid.read_text())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        os.kill(child, signal.SIGKILL)
        self.fail("the process that the command started is alive")


class Todo(Base):
    def command(self, body):
        self.profile(todo_command=["sh", "-c", body, "todo"])

    def test_the_command_is_called_with_its_argument(self):
        self.command('printf \'{"got": "%s %s"}\' "$1" "$2"')
        self.assertEqual(self.call("todo", "close", "7"), {"got": "close 7"})
        self.assertEqual(self.call("todo", "check"), {"got": "check "})

    def test_failures_are_an_error_and_exit_1(self):
        for body in ('echo \'{"error": "no such id"}\'', 'echo boom >&2; exit 3', "echo not json"):
            self.command(body)
            self.assertIn("error", self.call("todo", "check", code=1), body)
        self.profile()
        self.assertIn("error", self.call("todo", "check", code=1))

    def test_usage(self):
        self.call("todo", "drop", code=2)
        self.call("nonsense", code=2)
        self.call("who", code=2)


class DayRun(Base):
    """The real day.py, with a day_command that leaves a process behind."""

    def setUp(self):
        super().setUp()
        self.pid = self.tmp / "pid"
        self.profile(day_command=["sh", "-c", f"sleep 60 & echo $! > '{self.pid}'; wait", "x"])
        self.addCleanup(self.stop)

    def stop(self):
        if self.pid.is_file():
            with contextlib.suppress(OSError, ValueError):
                os.kill(int(self.pid.read_text()), signal.SIGKILL)

    def alive_after_a_moment(self, pid):
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            time.sleep(0.1)
        return True

    def test_at_the_limit_every_process_of_the_run_is_ended(self):
        with mock.patch.dict(panel.TIMEOUTS, {"day.py": 3}):
            got = self.call("data", "day")["day"]
        self.assertIn("did not end", got["error"])
        self.assertFalse(self.alive_after_a_moment(int(self.pid.read_text())))

    def test_no_second_run_while_one_is_alive(self):
        first = subprocess.Popen([sys.executable, "-I", str(ROOT / "scripts/panel.py"), "data", "day"], stdout=subprocess.DEVNULL,
                                 start_new_session=True)
        self.addCleanup(first.wait)
        for _ in range(100):
            if self.pid.is_file() and self.pid.read_text().strip():
                break
            time.sleep(0.1)
        first.kill()  # panel.py dies, its day.py lives on
        first.wait()
        with mock.patch.object(panel, "LOCK_WAIT", 0.3):
            got = self.call("data", "day")["day"]
        self.assertIn("still running", got["error"])
        group = os.getpgid(int(self.pid.read_text()))
        os.killpg(group, signal.SIGKILL)

    def test_the_limit_is_above_what_day_may_take(self):
        self.assertGreater(panel.TIMEOUTS["day.py"], 90 + 120)  # day_command, then its own list


class DayShared(Base):
    """A second reader while another holds the day: it waits, then takes what the last run gave."""

    def setUp(self):
        super().setUp()
        self.profile(day_command=["echo", "Waits on you: 0"])
        self.first = self.call("data", "day")["day"]
        self.held = open(panel.day_lock(), "a")
        self.addCleanup(self.held.close)
        fcntl.flock(self.held, fcntl.LOCK_EX)

    def again(self, wait=0.3):
        with mock.patch.object(panel, "LOCK_WAIT", wait):
            return self.call("data", "day")["day"]

    def test_the_last_result_is_used(self):
        self.assertEqual(self.again(), self.first)

    def test_an_old_result_is_not_used(self):
        with mock.patch.object(panel.time, "time", lambda: time.monotonic() + 10 ** 10):
            self.assertIn("still running", self.again()["error"])

    def test_the_reader_waits_for_the_lock(self):
        self.profile(day_command=["echo", "fresh"])
        threading.Timer(0.5, fcntl.flock, (self.held, fcntl.LOCK_UN)).start()
        self.assertEqual(self.again(wait=10), {"lines": ["fresh --json"]})


class CommandLine(Base):
    def test_data_from_the_real_scripts(self):
        self.profile(todo_command=[])
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/panel.py"), "data"], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got["sweep"]["sessions"], [])
        self.assertEqual(got["day"]["rows"], [])
        self.assertIn("GitHub: the profile names no code_owners", got["day"]["unavailable"])


if __name__ == "__main__":
    unittest.main()
