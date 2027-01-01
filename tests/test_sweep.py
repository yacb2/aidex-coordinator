#!/usr/bin/env python3
"""scripts/sweep.py against a throwaway project, session registry and transcripts, with ps faked."""
import contextlib
import datetime
import fcntl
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
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("sweep", ROOT / "scripts/sweep.py")
sweep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sweep)

START = "Thu Dec 24 09:00:00 2026"
NOW = sweep.as_ms("2026-12-24T12:00:00Z") / 1000


def at(clock):
    return f"2026-12-24T{clock}:00.000Z"


def says(text, clock="11:00"):
    return {"type": "assistant", "timestamp": at(clock), "message": {"content": [{"type": "text", "text": text}]}}


def sends(message, clock="10:00", tool="SendMessage"):
    return {"type": "assistant", "timestamp": at(clock),
            "message": {"content": [{"type": "tool_use", "name": tool, "input": {"to": "coordinator", "message": message}}]}}


def user(text, clock="10:30", kind="human", **more):
    return {"type": "user", "timestamp": at(clock), "origin": {"kind": kind}, "message": {"content": text}, **more}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project, self.config = self.tmp / "acme", self.tmp / "config"
        for d in (self.project / ".context/profiles", self.config / "sessions", self.config / "tmp/coordinator-parked"):
            d.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.project), "CLAUDE_CONFIG_DIR": str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        self.procs = {}
        self.profile()

    def profile(self, **value):
        (self.project / ".context/profiles/coordinator.json").write_text(json.dumps(value))

    def transcript(self, sid, cwd, records):
        folder = self.config / "projects" / "".join(c if c.isascii() and c.isalnum() else "-" for c in str(cwd))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")

    def session(self, name, pid, *records, cwd=None, **more):
        cwd = str(cwd or self.project)
        self.procs.setdefault(pid, (1, "claude", "claude", START))
        (self.config / f"sessions/{pid}.json").write_text(json.dumps(
            {"pid": pid, "name": name, "sessionId": f"s{pid}", "cwd": cwd, "procStart": START, "status": "idle",
             "updatedAt": sweep.as_ms(at("11:30")), **more}))
        self.transcript(f"s{pid}", cwd, records)

    def park(self, name, sid, *records, **more):
        (self.config / f"tmp/coordinator-parked/{sid}.json").write_text(json.dumps(
            {"name": name, "sessionId": sid, "cwd": str(self.project), "parkedAt": "2026-12-24T10:00:00Z", **more}))
        self.transcript(sid, self.project, records)

    def run_ps(self, argv):
        if argv == ["ps", "-axo", "pid=,ppid=,lstart=,comm="]:
            return True, "".join(f"{n} {p[0]} {p[3]} {p[1]}\n" for n, p in self.procs.items())
        if argv == ["ps", "-axo", "pid=,command="]:
            return True, "".join(f"{n} {p[2]}\n" for n, p in self.procs.items())
        raise AssertionError(argv)

    def text(self, *args, run=None, rc=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sweep.main(list(args), run=run or self.run_ps, now=NOW), rc)
        return out.getvalue().rstrip("\n").split("\n")

    def data(self, *args):
        return json.loads("\n".join(self.text("--json", *args)))

    def one(self, *args):
        return self.data(*args)["sessions"][0]

    def names(self, *args):
        return [s["name"] for s in self.data(*args)["sessions"]]


class Listed(Base):
    def test_what_a_session_shows(self):
        self.session("AC-12 form", 10, sends("[AC-12 form] POSTED: change 40 is open"), user("go on"), says("Waiting for\n the review."))
        self.assertEqual(self.text(), [
            "AC-12 form | idle | 30m ago | other", "  report 2h00m ago: POSTED: change 40 is open",
            "  the owner wrote there 1h30m ago: go on", "  text 1h00m ago: Waiting for the review."])

    def test_only_sessions_under_the_roots(self):
        self.profile(project_roots=["~/code", "../side"])
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")}):
            for pid, folder in enumerate(("home/code", "home/code/web/src", "side", "acme", "home/code-old"), 10):
                self.session(folder, pid, cwd=self.tmp / folder)
            self.assertEqual(self.names(), ["home/code", "home/code/web/src", "side"])

    def test_without_roots_the_project_folder_counts(self):
        self.session("in", 10, cwd=self.project / "web")
        self.session("out", 11, cwd=self.tmp / "other")
        self.assertEqual(self.names(), ["in"])

    def test_a_name_is_found_in_any_folder_and_a_wrong_one_is_said(self):
        self.session("out", 11, cwd=self.tmp / "other")
        self.session("in", 10)
        self.assertEqual(self.names("out"), ["out"])
        for name in ("nobody", "ou", "OUT"):
            self.assertEqual(self.text(name), [f"{name}: no session with that name"])
        self.assertEqual(self.text("--changed", "nobody"), ["nobody: no session with that name"])

    def test_the_coordinator_and_a_session_without_a_name_are_left_out(self):
        self.profile(coordinator="hub")
        for pid, name in enumerate(("hub", "Hub (3)", "hub notes", "", None), 10):
            self.session(name, pid)
        self.assertEqual(self.names(), ["hub notes"])

    def test_a_dead_or_reused_pid_is_not_a_session(self):
        self.session("dead", 10)
        self.session("reused", 11)
        self.session("no start", 12, procStart=None)
        del self.procs[10]
        self.procs[11] = (1, "claude", "claude", "Thu Dec 24 09:00:01 2026")
        self.assertEqual(self.text(), ["no session under the project roots"])

    def test_a_broken_file_does_not_stop_the_sweep(self):
        self.session("AC-1", 10, says("fine"))
        (self.config / "sessions/11.json").write_text("{")
        (self.config / "sessions/12.json").write_text("[]")
        (self.config / "tmp/coordinator-parked/x.json").write_text("nope")
        self.assertEqual(self.names(), ["AC-1"])

    def test_no_transcript(self):
        self.session("AC-1", 10)
        shutil.rmtree(self.config / "projects")
        self.assertEqual(self.text()[-1], "  no text in its transcript")

    def test_ps_unavailable_never_reads_as_no_sessions(self):
        self.session("AC-1", 10)
        self.assertEqual(self.text("--changed", run=lambda argv: (False, ""), rc=1),
                         ["sweep: unavailable: ps, so no session can be told alive"])
        self.assertEqual(list(self.config.glob("tmp/coordinator-sweep-*")), [])

    def test_no_profile_and_a_wrong_option(self):
        (self.project / ".context/profiles/coordinator.json").unlink()
        self.assertIn("no profile", self.text(rc=1)[0])
        self.assertIn("unknown option --jso", self.text("--jso", rc=2)[0])

    def test_a_long_transcript_is_read_further_back_for_its_text(self):
        noise = {"type": "user", "message": {"content": "x" * 900}}
        with mock.patch.object(sweep, "TAILS", (1000, 10000)):
            self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: a go"), *[noise] * 4, says("later"))
            self.assertEqual((self.one()["text"], self.one()["report"]["body"]), ("later", "a go"))
            self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: a go"), *[noise] * 20, says("later"))
            self.assertIn("  no report in the part of its transcript that was read", self.text())
            self.session("AC-1", 10, says("found"), *[noise] * 4)
            self.assertEqual(self.one()["text"], "found")
            self.session("AC-1", 10, says("too far"), *[noise] * 20)
            self.assertIsNone(self.one()["text"])


    def test_a_long_text_shows_its_end_too(self):
        self.session("AC-1", 10, says("Start. " + "x" * 400 + " Shall I merge?"))
        last = self.text()[-1]
        self.assertTrue(last.startswith("  text 1h00m ago: Start. xxx") and last.endswith("xxx Shall I merge?"), last)
        self.assertIn(" ... ", last)
        self.session("AC-1", 10, says("y" * sweep.SHOWN))
        self.assertTrue(self.text()[-1].endswith(": " + "y" * sweep.SHOWN))

    def test_the_start_of_a_process_is_read_in_utc(self):
        with mock.patch.dict(os.environ, {"TZ": "Asia/Tokyo"}):
            ok, procs = sweep.turns.processes(sweep.run_utc)
        started = datetime.datetime.strptime(procs[os.getpid()][1], "%a %b %d %H:%M:%S %Y").replace(tzinfo=datetime.timezone.utc)
        self.assertTrue(ok)
        self.assertLess(abs(time.time() - started.timestamp()), 600)


class Said(Base):
    def report(self, *records):
        self.session("AC-1", 10, *records)
        return self.one()["report"]

    def test_the_last_report_that_says_how_it_is(self):
        got = self.report(sends("[AC-1] NEEDS-OWNER: a go", "09:00"), sends("[AC-1] FOUND: a bug", "09:30"),
                          sends("[AC-1] looks odd", "09:40"), sends("hello [AC-1] DONE: no", "09:50"), sends("[AC-1] done: no", "09:51"),
                          sends("", "09:52"), sends(None, "09:53"), sends("[AC-1] DONE: not sent", "09:55", tool="Bash"))
        self.assertEqual(got, {"event": "NEEDS-OWNER", "body": "a go", "at": sweep.as_ms(at("09:00"))})

    def test_the_project_name_of_an_event(self):
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        self.assertEqual(self.report(sends("[AC-1] NEEDS-ROBIN: a go"))["event"], "NEEDS-OWNER")
        self.assertIn("NEEDS-ROBIN: a go", self.text()[1])

    def test_the_last_of_two_reports_in_one_message(self):
        two = sends("[AC-1] POSTED: x")
        two["message"]["content"] += sends("[AC-1] DONE: y")["message"]["content"]
        self.assertEqual(self.report(two)["event"], "DONE")

    def test_an_update_does_not_hide_what_still_waits(self):
        for before, waits in [(["NEEDS-OWNER"], "NEEDS-OWNER"), (["PAGE-READY", "UPDATE"], "PAGE-READY"), (["NEEDS-OWNER", "FOUND"], "NEEDS-OWNER"),
                              (["BLOCKED"], "BLOCKED"), (["NEEDS-OWNER", "BLOCKED"], "NEEDS-OWNER"), (["NEEDS-OWNER", "POSTED"], None), (["DONE"], None), ([], None)]:
            with self.subTest(before=before):
                self.session("AC-1", 10, *[sends(f"[AC-1] {e}: a go", "09:00") for e in before], sends("[AC-1] UPDATE: x", "09:30"))
                s = self.one()
                self.assertEqual((s["report"]["event"], s["before"] and s["before"]["event"]), ("UPDATE", waits))
        for later, waits in [(["PAGE-READY"], True), (["BLOCKED", "NEEDS-TOOL"], True), (["POSTED"], False), (["DONE", "PAGE-READY"], False)]:
            self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: a go", "09:00"), *[sends(f"[AC-1] {e}: x", "09:30") for e in later])
            self.assertEqual(bool(self.one()["before"]), waits, later)
        self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: a go", "09:00"), user("yes", "09:10"), sends("[AC-1] PAGE-READY: x", "09:30"))
        self.assertIsNone(self.one()["before"], "answered")
        self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: a go", "09:00"), sends("[AC-1] UPDATE: x", "09:30"))
        self.assertEqual(self.text()[1:3], ["  report 2h30m ago: UPDATE: x", "  before it, 3h00m ago: NEEDS-OWNER: a go"])

    def test_the_questions_nothing_settled(self):
        table = [(["PAGE-READY", "BLOCKED", "UPDATE"], ["PAGE-READY"]), (["NEEDS-OWNER", "PAGE-READY"], ["NEEDS-OWNER", "PAGE-READY"]),
                 (["PAGE-READY", "NEEDS-OWNER"], ["NEEDS-OWNER", "PAGE-READY"]),
                 (["NEEDS-OWNER", "BLOCKED", "UPDATE", "FOUND"], ["NEEDS-OWNER"]), (["NEEDS-OWNER", "POSTED"], []),
                 (["PAGE-READY", "DONE", "BLOCKED"], []), (["POSTED", "NEEDS-OWNER"], ["NEEDS-OWNER"]), (["BLOCKED"], [])]
        for events, waits in table:
            with self.subTest(events=events):
                self.session("AC-1", 10, *[sends(f"[AC-1] {e}: a go", "09:00") for e in events])
                self.assertEqual(sorted(self.one()["questions"]), waits)
        self.session("AC-1", 10, sends("[AC-1] NEEDS-OWNER: first", "09:00"), sends("[AC-1] NEEDS-OWNER: second", "09:10"))
        self.assertEqual(self.one()["questions"]["NEEDS-OWNER"]["body"], "second")
        self.session("AC-1", 10, sends("[AC-1] PAGE-READY: a page", "09:00"), user("go", "09:10"), sends("[AC-1] UPDATE: x", "09:30"))
        self.assertEqual(self.one()["questions"], {}, "answered")

    def test_no_report(self):
        self.assertIsNone(self.report(says("[AC-1] DONE: only said")))

    def test_what_counts_as_the_owner(self):
        answers = {"toolUseResult": {"answers": {"Which?": "A"}}}
        queued = {"type": "attachment", "timestamp": at("10:30"), "attachment": {"type": "queued_command", "origin": {"kind": "human"}}}
        for label, rec, counts in [
            ("typed", user("go"), True), ("queued", queued, True), ("dialog", user("x", kind="", **answers), True),
            ("dialog without an answer", user("x", kind="", toolUseResult={"answers": {}}), False),
            ("a paste", user("[Image #1] look"), True), ("blocks", user([{"type": "text", "text": "go"}]), True),
            ("the watcher", user("[park-watcher] WAKE: new events"), False),
            ("the coordinator, on the command line", user("[coordinator (2)] Reopened once more"), False),
            ("the watcher, queued", {**queued, "attachment": {**queued["attachment"], "prompt": "[park-watcher] WAKE: x"}}, False),
            ("peer", user("[c] UPDATE: x", kind="peer"), False), ("added by the program", user("x", isMeta=True), False),
            ("tool result", {"type": "user", "timestamp": at("10:30"), "toolUseResult": "ok", "message": {"content": []}}, False),
        ]:
            with self.subTest(label):
                self.session("AC-1", 10, rec, says("x"))
                self.assertEqual(self.one()["ownerAt"], sweep.as_ms(at("10:30")) if counts else None)


class Windows(Base):
    def test_where_a_session_shows(self):
        def p(parent, comm, command=None):
            return parent, comm, command or comm, START

        inside = {10: p(20, "claude"), 20: p(1, "abduco", "/opt/bin/abduco -n slot-1 claude")}
        client = {30: p(31, "abduco", "abduco -a slot-1")}
        for label, procs, want in [
            ("no client", inside, ("none", ["AC-1"])),
            ("client in a terminal", {**inside, **client, 31: p(32, "-zsh"), 32: p(1, "/Applications/Ghostty.app/Contents/MacOS/ghostty")},
             ("ghostty", [])),
            ("client elsewhere", {**inside, **client, 31: p(1, "sshd")}, ("other", [])),
            ("client of another", {**inside, 30: p(31, "abduco", "abduco -a slot-10"), 31: p(1, "ghostty")}, ("none", ["AC-1"])),
            ("a wrapper between", {**inside, 10: p(15, "claude"), 15: p(20, "sh")}, ("none", ["AC-1"])),
            ("no abduco", {10: p(31, "claude"), 31: p(32, "zsh"), 32: p(1, "/x/iTerm2")}, ("iterm2", [])),
        ]:
            with self.subTest(label):
                self.procs = dict(procs)
                self.session("AC-1", 10, says("x"))
                d = self.data()
                self.assertEqual((d["sessions"][0]["window"], d["detached"]), want)

    def test_a_session_is_left_out_only_when_all_that_shows_it_is(self):
        def p(parent, comm, command=None):
            return parent, START, comm, command or comm
        slot = {10: p(20, "claude"), 20: p(1, "abduco", "abduco -n slot-1 claude")}
        zed = {30: p(31, "abduco", "abduco -a slot-1"), 31: p(1, "/x/zed")}
        ghostty = {40: p(41, "abduco", "abduco -a slot-1"), 41: p(1, "/x/ghostty")}
        ssh = {50: p(51, "abduco", "abduco -a slot-1"), 51: p(1, "sshd")}
        for procs, out in ((slot, False), ({**slot, **zed}, True), ({**slot, **zed, **ghostty}, False), ({**slot, **ghostty, **zed}, False),
                           ({**slot, **zed, **ssh}, False), ({10: p(31, "claude"), 31: p(1, "/x/zed")}, True)):
            s = {"terminals": sweep.window_of(10, procs)[2]}
            self.assertEqual(sweep.left_out(s, {"leave_out_terminals": ["zed"]}), out, procs)
            self.assertFalse(sweep.left_out(s, {"leave_out_terminals": []}))


class Parked(Base):
    def test_a_parked_session_says_what_wakes_it(self):
        self.park("AC-2 wait", "p1", sends("[AC-2 wait] POSTED: x", "09:00"), says("parking", "09:10"),
                  targets=[["change", "shop#4"]], until=["2026-12-25T09:00"], files=["/nowhere/x"], error="tracker down")
        self.assertEqual(self.text()[:3], [
            "AC-2 wait | parked | 2h00m ago | waits on change shop#4, until 2026-12-25T09:00, file /nowhere/x, a message",
            "  error: tracker down", "  report 3h00m ago: POSTED: x"])
        self.assertEqual(self.data()["detached"], [])

    def test_a_claim_is_listed_as_waking_with_its_error(self):
        self.park("AC-2 wait", "w1", error="wake failed: nope")
        folder = self.config / "tmp/coordinator-parked"
        (folder / "w1.json").rename(folder / "w1.waking")
        out = "\n".join(self.text())
        self.assertIn("AC-2 wait | waking |", out)
        self.assertIn("error: wake failed: nope", out)
        self.assertNotIn("no window", out)
        self.park("AC-2 wait", "w1")
        self.assertNotIn("waking", "\n".join(self.text()))

    def test_a_record_of_another_shape_is_listed_with_its_error(self):
        self.park("AC-3 odd", "o1", targets=5, until="x", files=None, error="cannot be served")
        self.assertIn("  error: cannot be served", self.text())

    def test_a_record_of_a_session_that_is_back_is_not_listed_twice(self):
        self.session("AC-2 wait", 10)
        self.park("AC-2 wait", "s10")
        self.assertEqual([s["status"] for s in self.data()["sessions"]], ["idle"])

    def test_records_of_other_folders(self):
        self.park("AC-2 wait", "p1", cwd="/nowhere/else")
        self.assertEqual(self.names(), [])
        self.assertEqual(self.names("AC-2 wait"), ["AC-2 wait"])


class Changed(Base):
    def test_new_changed_same_and_gone(self):
        self.session("a", 10, says("one"))
        self.session("b", 11, says("one"))
        self.assertEqual(self.names("--changed"), ["a", "b"])
        self.assertEqual(self.text("--changed"), ["nothing changed"])
        for label, text, more, changed in [("only its age", "one", {"updatedAt": 1}, []), ("text", "x" * 400 + "1", {}, ["a"]),
                                           ("the end of a long text", "x" * 400 + "2", {}, ["a"]),
                                           ("status", "x" * 400 + "2", {"status": "busy"}, ["a"])]:
            with self.subTest(label):
                self.session("a", 10, says(text), **more)
                self.assertEqual(self.names("--changed"), changed)
        del self.procs[11]
        self.assertEqual(self.text("--changed"), ["b: gone"])
        self.assertEqual(self.text("--changed"), ["nothing changed"])

    def test_one_name_leaves_the_others_for_the_next_sweep(self):
        for pid, name in ((10, "a"), (11, "b"), (12, "c")):
            self.session(name, pid)
        self.names("--changed")
        self.assertEqual(self.text("--changed", "a"), ["nothing changed"])
        del self.procs[11], self.procs[12]
        self.assertEqual(self.data("--changed", "b")["gone"], ["b"])
        self.assertEqual(self.data("--changed")["gone"], ["c"])

    def test_a_session_that_moved_to_another_folder_is_not_gone(self):
        self.session("a", 10)
        self.names("--changed")
        self.session("a", 10, cwd=self.tmp / "other")
        self.assertEqual(self.data("--changed")["gone"], [])

    def test_the_records_have_the_folder_of_the_profile(self):
        self.park("a", "s1")
        self.profile(parked_folder=str(self.project / "lab"))
        self.assertEqual(self.data()["sessions"], [])
        (self.config / "tmp/coordinator-parked").rename(self.project / "lab")
        self.assertEqual([s["name"] for s in self.data()["sessions"]], ["a"])

    def test_the_records_of_another_system_are_listed(self):
        other = self.tmp / "today"
        self.profile(other_parked_folders=[str(other), "/nowhere"])
        self.park("old", "s1")
        self.park("both", "s2", until=["2026-12-25T09:00"])
        (self.config / "tmp/coordinator-parked").rename(other)
        (self.config / "tmp/coordinator-parked").mkdir()
        self.park("both", "s2")
        (other / "x.waking").write_text((other / "s1.json").read_text())
        before = {f.name: f.read_text() for f in other.iterdir()}
        got = self.data()["sessions"]
        self.assertEqual([(s["name"], s["status"], s["waitsOn"]) for s in got], [("both", "parked", ["a message"]), ("old", "parked", ["a message"])])
        self.assertEqual({f.name: f.read_text() for f in other.iterdir()}, before)

    def test_a_parked_session_of_another_folder_is_not_gone(self):
        self.park("P", "p1", cwd="/nowhere/else")
        self.data("--changed", "P")
        self.assertEqual(self.data("--changed")["gone"], [])

    def test_a_new_id_under_the_same_name_is_not_gone(self):
        self.session("a", 10)
        self.names("--changed")
        self.session("a", 10, sessionId="other")
        self.assertEqual(self.data("--changed")["gone"], [])
        del self.procs[10]
        self.assertEqual(self.data("--changed")["gone"], ["a"])

    def test_a_live_session_with_an_unreadable_file_is_said_and_not_gone(self):
        self.session("a", 10)
        self.names("--changed")
        (self.config / "sessions/10.json").write_text("")
        self.assertEqual(self.text("--changed"), ["unreadable: the file of the live session with pid 10"])
        self.session("a", 10)
        self.assertEqual(self.text("--changed"), ["nothing changed"])

    def test_a_plain_sweep_keeps_nothing(self):
        self.session("a", 10)
        self.names()
        self.assertEqual(self.names("--changed"), ["a"])

    def test_a_session_that_parks_changed_and_is_not_gone(self):
        self.session("a", 10)
        self.names("--changed")
        del self.procs[10]
        self.park("a", "s10")
        got = self.data("--changed")
        self.assertEqual(([s["status"] for s in got["sessions"]], got["gone"]), (["parked"], []))


class TestTurn(Base):
    def test_who_has_it(self):
        lock = self.tmp / "e2e/lock"
        self.assertEqual(self.data()["test_turn"], "")
        self.profile(test_lock=str(lock))
        self.assertEqual(self.text()[0], "test turn: free")
        lock.parent.mkdir()
        lock.touch()
        self.assertEqual(self.text()[0], "test turn: free")
        with open(lock) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.text()[0], "test turn: held: holder unknown")
            (lock.parent / "lock.holder").write_text("project=shop pid=5\nmore\n")
            self.assertEqual(self.text()[0], "test turn: held: project=shop pid=5")
            self.assertNotIn("test turn", self.text("AC-1")[0])
        self.assertEqual(self.text()[0], "test turn: free")


if __name__ == "__main__":
    unittest.main()
