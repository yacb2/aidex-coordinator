#!/usr/bin/env python3
"""scripts/park.py against a throwaway Claude Code folder. A `sleep` started here stands for the session that has to end."""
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
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("park", ROOT / "scripts/park.py")
park = importlib.util.module_from_spec(spec)
spec.loader.exec_module(park)

START = "Thu Dec 24 09:00:00 2026"
NOW = park.sweep.as_ms("2026-12-24T12:00:00Z") / 1000
WAIT = ["ticket", "AC-12", "since", "2026-12-24T11:00:00Z"]


def report(event, clock="10:00"):
    return {"type": "assistant", "timestamp": f"2026-12-24T{clock}:00Z", "message": {"content": [
        {"type": "tool_use", "name": "SendMessage", "input": {"message": f"[AC-12 form] {event}: a go"}}]}}


def owner(stamp="2026-12-24T10:30:00Z"):
    return {"type": "user", "timestamp": stamp, "origin": {"kind": "human"}, "message": {"content": "yes"}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project, self.config = self.tmp / "acme", self.tmp / "config"
        (self.project / ".context/profiles").mkdir(parents=True)
        (self.config / "sessions").mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "AIDEX_COORDINATOR_PROJECT")}
        self.left = []
        for p in (mock.patch.dict(os.environ, {**env, "CLAUDE_CONFIG_DIR": str(self.config), "ACME_WORKER": "hub", "SECRET": "x"}, clear=True),
                  mock.patch.object(park, "start_leaving", lambda *a: self.left.append(a))):
            p.start()
            self.addCleanup(p.stop)
        self.profile()

    def profile(self, **value):
        (self.project / ".context/profiles/coordinator.json").write_text(json.dumps({"worker_marker": "ACME_WORKER", "ticket_command": ["true"], **value}))

    def session(self, pid, *records, start=START, status="busy", name="AC-12 form"):
        (self.config / f"sessions/{pid}.json").write_text(json.dumps(
            {"pid": pid, "name": name, "sessionId": "s1", "cwd": str(self.project), "procStart": start, "status": status}))
        folder = self.config / "projects" / "".join(c if c.isascii() and c.isalnum() else "-" for c in str(self.project))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))

    def record(self, sid="s1"):
        return park.sweep.record(self.config / f"tmp/coordinator-parked/{sid}.json")

    def call(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = park.main(list(args), now=NOW)
        return code, out.getvalue()


class Parking(Base):
    command = "claude --name x --settings /real.json do this with --settings /from/the/prompt.json --effort high"

    def setUp(self):
        super().setUp()
        self.procs = {os.getpid(): (40, START, "python3", "python3"), 40: (30, START, "zsh", "zsh"),
                      30: (20, START, "claude", self.command), 20: (1, START, "abduco", "/opt/abduco -n slot-1 claude")}
        p = mock.patch.object(park.turns, "processes", lambda run: (True, self.procs))
        p.start()
        self.addCleanup(p.stop)
        self.session(30)

    def test_the_record(self):
        self.profile(worker_env={"TRACE": "1"})
        os.environ["TRACE"] = "on"
        code, out = self.call("pr", "acme/shop.web#40", *WAIT, "until", "2030-01-02T09:30", "file", "/x/y z")
        self.assertEqual((code, self.left), (0, [(30, "2026-12-24T12:00:00.000Z")]), out)
        r = self.record()
        self.assertEqual(r.pop("env"), {"ACME_WORKER": "hub", "CLAUDE_CONFIG_DIR": str(self.config), "PATH": os.environ["PATH"], "TRACE": "on"})
        self.assertEqual(r, {
            "name": "AC-12 form", "sessionId": "s1", "cwd": str(self.project), "project": str(self.project), "slot": "slot-1",
            "flags": [],
            "targets": [["pr", "acme/shop.web#40"], ["ticket", "AC-12"]], "until": ["2030-01-02T09:30"], "files": ["/x/y z"],
            "since": "2026-12-24T11:00:00Z", "parkedAt": "2026-12-24T12:00:00.000Z"})
        self.assertIn("waits on pr acme/shop.web#40, ticket AC-12, until 2030-01-02T09:30, file /x/y z, a message", out)

    def test_a_session_in_a_folder_without_a_profile_parks_with_the_one_it_was_given(self):
        hub = self.tmp / "hub"
        (self.project / ".context").rename(hub.parent / "moved")
        hub.mkdir()
        (self.tmp / "moved").rename(hub / ".context")
        self.assertEqual(self.call("message")[0], 1)
        with mock.patch.dict(os.environ, {"AIDEX_COORDINATOR_PROJECT": str(hub)}):
            code, out = self.call("message")
        self.assertEqual(code, 0, out)
        r = self.record()
        self.assertEqual((r["project"], r["cwd"], r["env"]["AIDEX_COORDINATOR_PROJECT"]), (str(hub), str(self.project), str(hub)))

    def test_the_settings_come_from_the_launch_and_never_from_the_command_line(self):
        settings = self.tmp / "a b.json"
        settings.write_text("{}")
        for value, code in [(str(settings), 0), ("", 0), ("/nowhere/x.json", 1), ("a b.json", 1), ('{"hooks": {}}', 1), (str(self.tmp), 1)]:
            with self.subTest(value=value), mock.patch.dict(os.environ, {"AIDEX_COORDINATOR_SETTINGS": value}):
                got, out = self.call("message")
                self.assertEqual(got, code)
                r = self.record()
                if code:
                    self.assertIsNone(r)
                    self.assertIn("settings file", out)
                else:
                    self.assertEqual(r["flags"], ["--settings", value] if value else [])
                    self.assertEqual("AIDEX_COORDINATOR_SETTINGS" in r["env"], bool(value))
            shutil.rmtree(self.config / "tmp", ignore_errors=True)

    def test_the_records_have_the_folder_of_the_profile(self):
        self.profile(parked_folder=str(self.project / "lab"))
        with mock.patch.object(park, "still_open", lambda *a: park.log("said while it parks") or ""):
            self.assertEqual(self.call("message")[0], 0)
        self.assertEqual(sorted(f.name for f in (self.project / "lab").iterdir()), ["park.log", "s1.json"])
        self.assertFalse((self.config / "tmp").exists())

    def test_from_a_worktree_the_values_are_those_of_the_main_checkout(self):
        main, records = self.tmp / "main", self.tmp / "records"
        shutil.copytree(self.project / ".context/profiles", main / ".context/profiles")
        (main / ".context/profiles/coordinator.local.json").write_text(json.dumps({"parked_folder": str(records)}))
        (self.project / ".git").write_text(f"gitdir: {main}/.git/worktrees/acme\n")
        code, out = self.call(*WAIT)
        self.assertEqual(code, 0, out)
        self.assertEqual([p.name for p in records.glob("*.json")], ["s1.json"])
        self.assertIsNone(self.record())

    def test_a_folder_that_each_worktree_would_read_as_its_own_is_refused(self):
        for value in ("lab", "./lab", "../lab"):
            self.profile(parked_folder=value)
            code, out = self.call("message")
            self.assertEqual((code, self.left), (1, []), value)
            self.assertIn("'parked_folder' must be an absolute path", out)
        self.profile(other_parked_folders=["/x", "lab"])
        self.assertIn("'other_parked_folders' must be an absolute path", self.call("message")[1])
        self.profile(parked_folder="~/lab")
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(self.call("message")[0], 0)
        self.assertTrue((self.tmp / "lab/s1.json").is_file())

    def test_it_says_when_no_watcher_passes_there(self):
        alive = self.config / "tmp/coordinator-parked/watch.alive"
        for age, warned in ((None, True), (600, False), (601, True), (0, False)):
            with self.subTest(age=age):
                if age is not None:
                    alive.parent.mkdir(parents=True, exist_ok=True)
                    alive.touch()
                    os.utime(alive, (NOW - age, NOW - age))
                code, out = self.call("message")
                self.assertEqual((code, "nothing will wake it" in out), (0, warned), out)

    def test_a_ticket_that_nothing_reads_is_refused(self):
        self.profile(ticket_command=[])
        code, out = self.call(*WAIT)
        self.assertEqual((code, self.record(), self.left), (1, None, []))
        self.assertIn("ticket_command", out)
        self.assertEqual(self.call("pr", "acme/shop#40", *WAIT[2:])[0], 0)

    def test_a_record_is_only_for_its_owner(self):
        self.assertEqual(self.call("message")[0], 0)
        self.assertEqual((self.config / "tmp/coordinator-parked/s1.json").stat().st_mode & 0o777, 0o600)

    def test_only_a_message(self):
        self.assertEqual(self.call("message")[0], 0)
        r = self.record()
        self.assertEqual((r["targets"], r["until"], r["files"], r["since"]), ([], [], [], "2026-12-24T12:00:00Z"))

    def test_wrong_calls_record_nothing(self):
        for args in [(), ("message", "x"), ("pr", "acme/shop#40"), ("pr", "shop#40", "since", "2026-12-24T11:00:00Z"), ("pr",),
                     ("ticket", "ac-12", *WAIT[2:]), ("ticket", "AC-12x", *WAIT[2:]), ("ticket", "AC-", *WAIT[2:]), ("ticket", "", *WAIT[2:]),
                     ("ticket", "AC-12\n", *WAIT[2:]), ("Ticket", "AC-12", *WAIT[2:]), ("ticket", "AC-12", "since", "2026-12-24T11:00:00"),
                     ("ticket", "AC-12", "since", "2026-12-24T12:01:01Z"), ("ticket", "AC-12", "since", "2026-13-24T11:00:00Z"),
                     (*WAIT, "since", "2026-12-24T11:00:00Z"), ("until", "2026-12-24"), ("until", time.strftime("%Y-%m-%dT%H:%M", time.localtime(NOW - 60))),
                     ("until", "2030-02-30T10:00"), ("file", "x/y"), ("tell", "x"), ("related", "x", "pr")]:
            with self.subTest(args=args):
                self.assertEqual(self.call(*args)[0], 2)
        self.assertEqual((self.record(), self.left), (None, []))

    def test_something_of_the_owner_open(self):
        for label, records, code in [
            ("asked", [report("NEEDS-OWNER")], 4), ("asked, then an update", [report("NEEDS-OWNER"), report("UPDATE", "10:20")], 4),
            ("answered", [report("NEEDS-OWNER"), owner()], 0), ("written before", [owner("2026-12-24T09:00:00Z"), report("NEEDS-OWNER")], 4),
            ("a page that asks nothing", [report("PAGE-READY")], 0), ("posted after", [report("NEEDS-OWNER"), report("POSTED", "10:20")], 0),
            ("a page after the question", [report("NEEDS-OWNER"), report("PAGE-READY", "10:20")], 4),
            ("blocked after the question", [report("NEEDS-OWNER"), report("BLOCKED", "10:20"), report("UPDATE", "10:25")], 4),
            ("answered, then a page", [report("NEEDS-OWNER"), owner(), report("PAGE-READY", "10:40")], 0), ("nothing", [], 0),
        ]:
            with self.subTest(label):
                self.session(30, *records)
                self.assertEqual(self.call(*WAIT)[0], code)
                self.assertEqual(self.record() is None, code == 4)
                shutil.rmtree(self.config / "tmp", ignore_errors=True)
        self.session(30, report("NEEDS-OWNER"))
        self.assertEqual(self.call("--answered", *WAIT)[0], 0)

    def test_the_check_of_the_project(self):
        def check(body):
            self.profile(park_check=["sh", "-c", body, "x"])
            return self.call(*WAIT)

        code, out = check('echo "row for $*"; exit 4')
        self.assertEqual((code, self.record()), (4, None))
        self.assertIn("row for ticket AC-12", out)
        self.assertEqual(check("exit 0"), (0, self.call(*WAIT)[1]))
        code, out = check("echo tracker down; exit 3")
        self.assertEqual(code, 0)
        self.assertIn("tracker down", out)
        self.assertIn("not looked at", (self.config / "tmp/coordinator-parked/park.log").read_text())
        self.assertEqual(self.call("message")[0], 0, "no targets, nothing to check")

    def test_who_cannot_park(self):
        self.session(30, name="Coordinator (2)")
        self.assertIn("the coordinator", self.call("message")[1])
        self.session(30)
        shutil.rmtree(self.config / "projects")
        self.assertIn("transcript", self.call("message")[1])
        self.session(30)
        shutil.rmtree(self.project / ".context")
        self.assertIn("no profile", self.call("message")[1])
        self.assertEqual((self.record(), self.left), (None, []))

    def test_outside_a_session_or_without_a_name(self):
        self.session(30, name="")
        self.assertIn("no name", self.call("message")[1])
        self.procs[30] = (20, "Thu Dec 24 09:00:01 2026", "claude", "claude")
        code, out = self.call("message")
        self.assertEqual((code, self.record()), (1, None))
        self.assertIn("registered session", out)


class Apart(Base):
    def test_the_helper_runs_apart_from_the_turn(self):
        mock.patch.stopall()
        with mock.patch.object(park.subprocess, "Popen") as popen:
            park.start_leaving(30, "2026-12-24T12:00:00.000Z")
        self.assertEqual(popen.call_args[0][0][1:], ["-I", str(ROOT / "scripts/park.py"), "leave", "30", "2026-12-24T12:00:00.000Z"])
        self.assertTrue(popen.call_args[1]["start_new_session"])


class Leaving(Base):
    parked_at = "2026-12-24T12:00:00.000Z"

    def setUp(self):
        super().setUp()
        self.child = subprocess.Popen(["sleep", "30"])
        self.addCleanup(self.child.wait)
        self.addCleanup(self.child.kill)
        for p in (mock.patch.object(park, "POLL", 0.01), mock.patch.object(park, "LIMIT", 0.6),
                  mock.patch.object(park.turns, "processes", self.processes)):
            p.start()
            self.addCleanup(p.stop)
        self.session(self.child.pid, status="idle")
        park.write(park.folder() / "s1.json", json.dumps({"name": "AC-12 form", "parkedAt": self.parked_at}))

    def leave(self):
        """(whether the process ended, whether it is still recorded as parked, last line of the log)."""
        park.leave(self.child.pid, self.parked_at)
        log = park.folder() / "park.log"
        return self.child.poll() is not None, self.record() is not None, log.read_text().split("Z ")[-1].strip() if log.exists() else ""

    def processes(self, run):
        return True, {} if self.child.poll() is not None else {self.child.pid: (1, START, "claude", "claude")}

    def test_an_idle_session_ends_and_stays_parked(self):
        with mock.patch.object(park, "LIMIT", 5), mock.patch.object(park, "POLL", 0.1):
            self.assertEqual(self.leave(), (True, True, "AC-12 form: parked, its process ended"))

    def test_ps_that_fails_after_the_signal_is_not_an_end(self):
        sent = []

        def processes(run):
            return (False, {}) if sent and len(sent) < 3 and not sent.append(1) else self.processes(run)
        with mock.patch.object(park.turns, "processes", processes), mock.patch.object(park.os, "kill", lambda *a: sent.append(a)):
            self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, it did not end when asked to"))

    def test_a_turn_that_does_not_end_drops_the_park(self):
        for status in ("busy", "shell", "waiting"):
            with self.subTest(status):
                park.write(park.folder() / "s1.json", json.dumps({"parkedAt": self.parked_at}))
                self.session(self.child.pid, status=status)
                self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, its turn did not end"))

    def test_a_question_after_it_parked_drops_the_park(self):
        for records in ([report("NEEDS-OWNER", "12:05")], [report("NEEDS-OWNER", "12:05"), report("PAGE-READY", "12:06")]):
            self.setUp()
            self.session(self.child.pid, *records, status="idle")
            self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, it asked the owner something after it parked"))

    def test_a_handoff_after_it_parked_drops_the_park(self):
        for clock, status, kept in (("12:05", "busy", False), ("12:05", "idle", False), ("12:00", "busy", False), ("11:59", "busy", True)):
            with self.subTest(clock=clock, status=status):
                self.setUp()
                self.session(self.child.pid, report("HANDOFF", clock), report("UPDATE", clock), status=status)
                looks = []

                def processes(run):  # the handoff ends the process, not this helper
                    looks.append(1)
                    return self.processes(run) if len(looks) < 3 or status == "idle" else (True, {})
                with mock.patch.object(park.turns, "processes", processes), mock.patch.object(park, "LIMIT", 20):  # a slow computer
                    ended, recorded, line = self.leave()
                self.assertEqual((ended, recorded), (False, kept))
                self.assertEqual(line, "AC-12 form: parked, its process ended" if kept else
                                 "AC-12 form: not parked, it handed off after it parked")

    def test_a_handoff_under_the_name_the_project_gives_it(self):
        self.profile(event_names={"HANDOFF": "PASSED-ON"})
        self.session(self.child.pid, report("PASSED-ON", "12:05"), status="idle")
        self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, it handed off after it parked"))

    def test_a_newer_park_is_left_to_its_own_helper(self):
        for status, records in (("busy", []), ("idle", [owner("2026-12-24T12:00:30Z")])):
            newer = {"name": "AC-12 form", "parkedAt": "2026-12-24T12:10:00.000Z"}
            park.write(park.folder() / "s1.json", json.dumps(newer))
            self.session(self.child.pid, *records, status=status)
            self.assertEqual(self.leave(), (False, True, ""))
            self.assertEqual(self.record(), newer)

    def test_another_session_in_the_same_process_is_not_ended(self):
        def processes(run):
            f = self.config / f"sessions/{self.child.pid}.json"
            f.write_text(json.dumps({**json.loads(f.read_text()), "sessionId": processes.id}))
            processes.id = "s2"
            return self.processes(run)
        processes.id = "s1"
        with mock.patch.object(park.turns, "processes", processes):
            self.assertEqual(self.leave()[:2], (False, False))

    def test_a_transcript_that_cannot_be_read_ends_nothing(self):
        shutil.rmtree(self.config / "projects")
        self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, its transcript cannot be read"))

    def test_ps_that_fails_at_first_is_tried_again(self):
        for fails in ([1], [2]):
            self.setUp()
            calls = []

            def processes(run):
                calls.append(1)
                return (False, {}) if len(calls) in fails else self.processes(run)
            with mock.patch.object(park.turns, "processes", processes), mock.patch.object(park, "LIMIT", 5):
                self.assertEqual(self.leave()[:2], (True, True))

    def test_messages_left_for_a_park_that_is_dropped_are_said(self):
        park.write(park.folder() / "s1.messages/1.txt", "x")
        self.session(self.child.pid, status="busy")
        self.assertIn("1 message left unread", self.leave()[2])

    def test_the_owner_writes_before_it_ends(self):
        self.session(self.child.pid, owner("2026-12-24T12:00:00.001Z"), status="idle")
        self.assertEqual(self.leave(), (False, False, "AC-12 form: not parked, the owner wrote there after it parked"))

    def test_a_pid_that_is_another_process_now_is_not_touched(self):
        self.session(self.child.pid, start="Thu Dec 24 09:00:01 2026", status="idle")
        self.assertEqual(self.leave()[0], False)

    def test_a_record_that_is_gone_ends_nothing(self):
        (park.folder() / "s1.json").unlink()
        self.assertEqual(self.leave(), (False, False, ""))

    def test_what_a_turn_wrote_with_nobody_there_is_kept(self):
        long, start = "\n".join(f"line {n}" for n in range(15)), {"type": "user", "origin": {"kind": "peer"}, "message": {"content": "look at it"}}
        def text(*blocks):
            return {"type": "assistant", "timestamp": "2026-12-24T11:59:00Z", "message": {"content": [{"type": "text", "text": b} for b in blocks]}}
        cron = {"type": "user", "isMeta": True, "promptSource": "system", "message": {"content": "Hourly check"}}
        inside = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}
        for records, kept in (([owner("2026-12-24T09:00:00Z"), text("old"), start, text(long), inside, text("Parked.")], long),
                              ([start, text(long.replace("line 0\n", ""))], None), ([start, text("| a |\n|---|\n| b |")], "| a |\n|---|\n| b |"),
                              ([start, text("a\n---\nb")], None), ([owner("2026-12-24T09:00:00Z"), text(long)], None),
                              ([start, owner("2026-12-24T09:00:00Z"), text(long)], None), ([start, text(long), start, text("Nothing new.")], None),
                              ([owner("2026-12-24T09:00:00Z"), cron, text(long)], long), ([start, text(long), cron, text("Nothing new.")], None),
                              ([start, text("| a | b |\n|:-:|:-:|\n| 1 | 2 |")], "| a | b |\n|:-:|:-:|\n| 1 | 2 |"),
                              ([text(long)], None), ([start, {"type": "user", "isMeta": True, "message": {"content": "a skill"}}, text(long)], long)):
            with self.subTest(records=records):
                self.session(self.child.pid, *records, status="idle")
                park.write(park.folder() / "s1.json", json.dumps({"name": "AC-12 form", "parkedAt": self.parked_at}))
                park.keep_result(park.folder() / "s1.json", {"name": "AC-12 form", "sessionId": "s1", "cwd": str(self.project)}, self.parked_at)
                self.assertEqual(self.record().get("lastText"), kept)
        self.assertEqual(self.record()["lastTextAt"], "2026-12-24T11:59:00Z")
        self.session(self.child.pid, start, text("first\n" * 2000), status="idle")
        with mock.patch.object(park, "LIMIT", 5), mock.patch.object(park, "POLL", 0.1):
            self.assertEqual(self.leave()[:2], (True, True))
        self.assertTrue(3900 < len(self.record()["lastText"]) <= 4000 and self.record()["lastText"].startswith("first\n"))

    def test_the_text_goes_in_no_newer_park(self):
        f = park.folder() / "s1.json"
        def newer(path):
            park.write(f, json.dumps({"parkedAt": "2026-12-24T12:05:00.000Z", "targets": [["pr", "acme/shop#1"]]}))
            return "text", "2026-12-24T11:59:00Z"
        with mock.patch.object(park.sweep, "unseen_result", newer):
            park.keep_result(f, {"name": "AC-12 form", "sessionId": "s1", "cwd": str(self.project)}, self.parked_at)
        self.assertEqual(self.record(), {"parkedAt": "2026-12-24T12:05:00.000Z", "targets": [["pr", "acme/shop#1"]]})

    def test_a_text_that_cannot_be_kept_stops_nothing(self):
        with mock.patch.object(park, "LIMIT", 5), mock.patch.object(park, "POLL", 0.1), mock.patch.object(park.sweep, "unseen_result", side_effect=OSError("x")):
            self.assertEqual(self.leave(), (True, True, "AC-12 form: parked, its process ended"))

    def test_in_a_terminal_that_is_left_out_no_window_command_runs(self):
        self.profile(window_commands="win", leave_out_terminals=["zed"])
        procs = {self.child.pid: (7, START, "claude", "claude"), 7: (1, START, "/Applications/Zed.app/Contents/MacOS/zed", "zed")}
        with mock.patch.object(park, "LIMIT", 5), mock.patch.object(park, "POLL", 0.1), mock.patch.object(park.subprocess, "run", side_effect=AssertionError), \
                mock.patch.object(park.turns, "processes", lambda run: (True, {} if self.child.poll() is not None else procs)):
            self.assertEqual(self.leave()[:2], (True, True))

    def test_with_window_commands_the_window_command_ends_it(self):
        self.profile(window_commands="win")
        real, calls = subprocess.run, []

        def run(argv, **kw):
            if str(argv[2:3]).find("window.py") < 0:
                return real(argv, **kw)
            calls.append(argv[3:])
            return subprocess.CompletedProcess(argv, 1, "", "refused: its status is busy")
        with mock.patch.object(park.subprocess, "run", run):
            ended, recorded, line = self.leave()
        self.assertEqual((ended, recorded, calls[0]), (False, False, ["close", "--keep", "AC-12 form"]))
        self.setUp()
        self.profile(window_commands="win")

        def closes(argv, **kw):
            if str(argv[2:3]).find("window.py") < 0:
                return real(argv, **kw)
            self.child.kill()
            return subprocess.CompletedProcess(argv, 0, "", "")
        with mock.patch.object(park.subprocess, "run", closes), mock.patch.object(park, "LIMIT", 5):
            self.assertEqual(self.leave(), (True, True, "AC-12 form: parked, its process ended"))
        self.assertIn("the close was refused: refused: its status is busy", line)


class Parked(Base):
    def setUp(self):
        super().setUp()
        park.write(park.folder() / "p1.json", json.dumps({"name": "AC-12 form", "sessionId": "p1", "cwd": str(self.project), "flags": [],
                                                                   "env": {"CLAUDE_CONFIG_DIR": str(self.config)}, "targets": [["ticket", "AC-12"]]}))
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)
        nobody = mock.patch.object(park.turns, "processes", lambda run: (True, {}))
        nobody.start()
        self.addCleanup(nobody.stop)

    def test_one_more_target(self):
        for _ in range(2):
            self.assertEqual(self.call("related", "AC-12 form", "pr", "acme/shop#4")[0], 0)
        self.assertEqual(self.record("p1")["targets"], [["ticket", "AC-12"], ["pr", "acme/shop#4"]])
        self.assertEqual(self.call("related", "AC-12 form", "pr", "shop#4")[0], 2)
        self.assertEqual(self.call("related", "AC-12", "pr", "acme/shop#4")[0], 1)
        self.profile(ticket_command=[])
        self.assertEqual(self.call("related", "AC-12 form", "ticket", "AC-13")[0], 1)
        self.assertEqual(self.record("p1")["targets"], [["ticket", "AC-12"], ["pr", "acme/shop#4"]])

    def test_a_message_is_left_in_a_file(self):
        self.assertEqual(self.call("tell", "AC-12 form", "first\nline")[0], 0)
        self.assertEqual(self.call("tell", "AC-12 form", "second")[0], 0)
        files = sorted((park.folder() / "p1.messages").iterdir())
        self.assertEqual([f.read_text() for f in files], ["first\nline", "second"])
        self.assertEqual({f.suffix for f in files}, {".txt"})
        self.assertEqual(self.call("tell", "AC-12 form", " \n")[0], 2)
        self.assertEqual(self.call("tell", "nobody", "x")[0], 1)

    def test_a_park_that_is_ended_by_name(self):
        code, out = self.call("end", "AC-12")
        self.assertEqual((code, self.record("p1") is not None), (1, True))
        self.call("tell", "AC-12 form", "x")
        code, out = self.call("end", "AC-12 form")
        self.assertEqual((code, self.record("p1")), (0, None))
        self.assertIn(f"cd {self.project} && env CLAUDE_CONFIG_DIR={self.config} claude --resume p1", out)
        self.assertIn("1 message left unread", out)
        self.assertEqual(self.call("end", "AC-12 form")[0], 1)
        self.assertEqual(self.call("end")[0], 2)

    def test_a_damaged_record_is_ended_too(self):
        for gone in ("cwd", "flags", "env", "sessionId"):
            whole = {"name": "AC-12 form", "sessionId": "p1", "cwd": "/x", "flags": [], "env": {}, "targets": []}
            park.write(park.folder() / "p1.json", json.dumps({k: v for k, v in whole.items() if k != gone}))
            with self.subTest(gone):
                code, out = self.call("end", "AC-12 form")
                self.assertEqual((code, self.record("p1")), (0, None))
                self.assertIn("no longer parked", out)

    def test_a_park_is_ended_only_between_two_passes_of_the_watcher(self):
        f = park.folder() / "p1.json"
        with open(park.folder() / "watch.flock", "a") as lock:  # a pass is at work, and it claims the record
            park.fcntl.flock(lock, park.fcntl.LOCK_EX)
            got = []
            ending = threading.Thread(target=lambda: got.append(self.call("end", "AC-12 form")))
            ending.start()
            ending.join(0.3)
            self.assertEqual((got, f.exists()), ([], True))
            f.rename(f.with_suffix(".waking"))
        ending.join(10)
        self.assertEqual(got[0][0], 1)
        self.assertIn("is being woken", got[0][1])
        self.assertTrue(f.with_suffix(".waking").exists())

    def test_with_a_bridge_the_message_goes_through_it(self):
        self.profile(bridge_client="/x/deliver")
        code, out = self.call("tell", "AC-12 form", "x")
        self.assertEqual(code, 1)
        self.assertIn("through it", out)
        self.assertFalse((park.folder() / "p1.messages").exists())

    def test_a_session_that_is_still_up_gets_no_file(self):
        self.session(30)
        f = self.config / "sessions/30.json"
        f.write_text(f.read_text().replace('"s1"', '"p1"'))
        with mock.patch.object(park.turns, "processes", lambda run: (True, {30: (1, START, "claude", "claude")})):
            for args in (("tell", "AC-12 form", "x"), ("related", "AC-12 form", "pr", "acme/shop#4"), ("end", "AC-12 form")):
                code, out = self.call(*args)
                self.assertEqual(code, 1)
                self.assertIn("SendMessage", out)
        with mock.patch.object(park.turns, "processes", lambda run: (False, {})):
            self.assertEqual(self.call("tell", "AC-12 form", "x")[0], 1)
        self.assertFalse((park.folder() / "p1.messages").exists())

    def test_one_that_is_waking_is_not_said_to_be_gone(self):
        (park.folder() / "p1.json").rename(park.folder() / "p1.waking")
        for args in (("tell", "AC-12 form", "x"), ("related", "AC-12 form", "pr", "acme/shop#4"), ("end", "AC-12 form")):
            code, out = self.call(*args)
            self.assertEqual(code, 1)
            self.assertIn("is being woken", out)
        self.assertFalse((park.folder() / "p1.messages").exists())
        park.write(park.folder() / "p1.json", json.dumps({"name": "AC-12 form", "sessionId": "p1", "targets": []}))
        self.assertEqual(self.call("related", "AC-12 form", "pr", "acme/shop#4")[0], 0)
        self.assertEqual(self.record("p1")["targets"], [["pr", "acme/shop#4"]], "a newer park wins over the old claim")

    def test_a_target_is_not_added_to_a_record_that_was_claimed_meanwhile(self):
        real = park.parked

        def claimed(name):
            found = real(name)
            (park.folder() / "p1.json").rename(park.folder() / "p1.waking")
            return found
        with mock.patch.object(park, "parked", claimed):
            code, out = self.call("related", "AC-12 form", "pr", "acme/shop#4")
        self.assertEqual((code, (park.folder() / "p1.json").exists()), (1, False))
        self.assertIn("try again", out)

    def test_two_with_one_name(self):
        park.write(park.folder() / "p2.json", json.dumps({"name": "AC-12 form", "sessionId": "p2", "targets": []}))
        self.assertIn("2 parked sessions", self.call("tell", "AC-12 form", "x")[1])


if __name__ == "__main__":
    unittest.main()
