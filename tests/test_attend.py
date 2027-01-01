#!/usr/bin/env python3
"""scripts/attend.py with a real window.py over a window command that writes down its calls; the lock of the screen is a fake."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("attend", ROOT / "scripts/attend.py")
attend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(attend)

NAME = "AC-12 login form"


def ask(question=100, name=NAME, where="none", dialog=0, sid=None):
    return {"id": sid or name, "name": name, "question": question, "dialog": dialog, "where": where}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in (".context/profiles", "win", "config"):
            (self.tmp / d).mkdir(parents=True)
        self.now = 1000
        self.locked, self.shown = [], "ghostty"  # what each look at the lock says, then False; where the session shows after its attach
        env = {"CLAUDE_PROJECT_DIR": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "config"), "PATH": "/usr/bin:/bin"}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(attend, "is_locked", lambda: self.locked.pop(0) if self.locked else False),
                  mock.patch.object(attend, "clock", lambda: self.now, create=True),
                  mock.patch.object(attend.window, "look", lambda script, name: {"sessions": [{"name": name, "window": self.shown}]})):
            p.start()
            self.addCleanup(p.stop)
        self.profile(window_commands="win")
        self.command("exit 0")

    def profile(self, **value):
        (self.tmp / ".context/profiles/coordinator.json").write_text(json.dumps(value))

    def command(self, end):
        (self.tmp / "win/attach.sh").write_text(f'echo "$*" >> "{self.tmp}/calls"\necho noise\n{end}\n')

    def call(self, *asks, free=None):
        """(exit code, what it printed, the sessions that the window command got in this call)."""
        (self.tmp / "calls").unlink(missing_ok=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = attend.main([json.dumps(asks), *([] if free is None else [json.dumps([{"id": n, "name": n, "at": 6} for n in free])])])
        calls = self.tmp / "calls"
        return code, json.loads(out.getvalue()) if code == 0 else None, calls.read_text().splitlines() if calls.exists() else []

    def opened(self, *asks):
        code, said, calls = self.call(*asks)
        self.assertEqual(code, 0)
        self.assertEqual(said["opened"], calls)
        return calls


class Taking(Base):
    def setUp(self):
        super().setUp()
        self.clients, self.away, self.status, self.changed = [70], True, "idle", 6
        (self.tmp / "win/detach.sh").write_text(f'echo "detach $*" >> "{self.tmp}/calls"\n[ ! -f "{self.tmp}/refuses" ] || exit 1\n')
        for p in (mock.patch.object(attend, "is_away", lambda: self.away),
                  mock.patch.object(attend.window, "look", lambda script, name: {"sessions": [
                      {"name": name, "window": self.shown, "status": self.status, "updatedAt": self.changed, "clients": self.clients}]})):
            p.start()
            self.addCleanup(p.stop)
        real = attend.subprocess.run
        # window.py looks at the sessions of this Mac: here only its command counts.
        def run(argv, **more):
            if argv[2:3] == [str(attend.HERE / "window.py")]:
                argv = ["sh", str(self.tmp / f"win/{argv[3]}.sh"), argv[4]]
            return real(argv, **more)
        p = mock.patch.object(attend.subprocess, "run", run)
        p.start()
        self.addCleanup(p.stop)
        self.box()
        self.assertEqual(self.call(ask())[2], [NAME])

    def box(self, said="empty", age=0):
        file = self.tmp / "config/tmp/coordinator-drafts" / NAME
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(said)
        os.utime(file, (self.now - age, self.now - age))

    def test_a_text_that_was_not_sent_keeps_the_window_and_so_does_what_nobody_can_tell(self):
        for said, age in (("text", 0), ("", 0), ("emptyish", 0), ("empty", attend.TOLD + 1), ("empty", -60)):
            with self.subTest(said, age=age):
                self.box(said, age)
                self.assertEqual(self.taken(), [])
        (self.tmp / "config/tmp/coordinator-drafts" / NAME).unlink()
        self.assertEqual(self.taken(), [])
        self.box("empty", attend.TOLD)
        self.assertEqual(self.taken(), [NAME])

    def taken(self):
        return self.call(free=[NAME])[1]["taken"]

    def test_the_one_that_was_opened_here_goes_once(self):
        self.assertEqual(self.taken(), [NAME])
        self.assertEqual(self.taken(), [])
        self.assertEqual(self.call(ask())[2], [])  # the old ask does not bring it back
        self.assertEqual(self.call(ask(question=200))[2], [NAME])
        self.assertEqual(self.taken(), [NAME])

    def test_one_that_is_open_again_after_a_look_is_still_the_same(self):
        self.call(ask(where="window"))
        self.assertEqual(self.taken(), [NAME])

    def test_another_window_of_that_session_is_not_ours(self):
        self.clients = [71]
        self.assertEqual(self.taken(), [])
        self.clients = [70]
        self.assertEqual(self.taken(), [])

    def test_one_that_was_there_before_stays(self):
        self.assertEqual(self.call(ask(name="b", where="window"), free=["b"])[1]["taken"], [])
        self.assertEqual(self.call(free=["never seen"])[1]["taken"], [])

    def test_one_the_owner_asked_to_see_stays(self):
        lock = attend.window.lock_of(NAME)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("")
        os.utime(lock, (self.now, self.now))
        self.assertEqual(self.taken(), [])
        os.utime(lock, (1, 1))
        self.assertEqual(self.taken(), [])

    def test_a_press_while_it_opens_counts(self):
        real, lock = attend.attach, attend.window.lock_of(NAME)

        def slow(name):
            out = real(name)
            lock.write_text("")
            os.utime(lock, (self.now + 10, self.now + 10))
            self.now += 30
            return out
        with mock.patch.object(attend, "attach", slow):
            self.assertEqual(self.call(ask(question=200))[2], [NAME])
        self.assertEqual(self.taken(), [])

    def test_one_that_changed_since_the_list_stays_for_now(self):
        self.changed = 7
        self.assertEqual(self.taken(), [])
        self.changed, self.status = 6, "busy"
        self.assertEqual(self.taken(), [])
        self.status = "idle"
        self.assertEqual(self.taken(), [NAME])

    def test_a_press_from_before_it_opened_counts_no_more(self):
        lock = attend.window.lock_of(NAME)
        lock.write_text("")
        os.utime(lock, (self.now - 1, self.now - 1))
        self.assertEqual(self.taken(), [NAME])

    def test_nothing_goes_while_the_owner_is_there_or_the_screen_is_locked(self):
        self.away = False
        self.assertEqual(self.taken(), [])
        self.away, self.locked = True, [True]
        self.assertEqual(self.taken(), [])
        self.assertEqual(self.taken(), [NAME])

    def test_one_that_is_refused_is_tried_again_later(self):
        (self.tmp / "refuses").write_text("")
        self.assertIn("not taken away", self.call(free=[NAME])[1]["failed"][NAME])
        (self.tmp / "refuses").unlink()
        self.assertEqual(self.taken(), [])
        self.now += attend.RETRY_MOST
        self.box()
        self.assertEqual(self.taken(), [NAME])

    def test_wrong_lists(self):
        for args in ([], ["[]", "{}"], ["[]", '[{"id": "a"}]'], ["[]", '[{"id": "a", "name": "a"}]'], ["[]", "[]", "[]"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(attend.main(args), 2, args)


class Away(unittest.TestCase):
    def test_only_a_time_that_was_read_and_is_long_enough(self):
        for said, away in ((f'"HIDIdleTime" = {600 * 10**9}', True), (f'"HIDIdleTime" = {599 * 10**9}', False), ("", False)):
            with mock.patch.object(attend.subprocess, "run", return_value=mock.Mock(stdout=said)):
                self.assertEqual(attend.is_away(), away, said)
        with mock.patch.object(attend.subprocess, "run", side_effect=OSError):
            self.assertFalse(attend.is_away())


class Windows(Base):
    def test_one_that_asks_with_no_window_gets_one_once(self):
        self.assertEqual(self.opened(ask()), [NAME])
        self.assertEqual(self.opened(ask()), [])

    def test_one_that_the_owner_closed_comes_back_only_with_a_new_ask(self):
        self.assertEqual(self.opened(ask(where="window")), [])
        for question, want in ((100, []), (99, []), (101, [NAME]), (101, [])):
            with self.subTest(question):
                self.assertEqual(self.opened(ask(question)), want)

    def test_each_dialog_is_an_ask_of_its_own(self):
        for dialog, want in ((7, [NAME]), (7, []), (8, [NAME]), (8, [])):
            with self.subTest(dialog):
                self.assertEqual(self.opened(ask(0, dialog=dialog)), want)

    def test_a_dialog_older_than_a_question_that_had_its_window_is_still_new(self):
        self.assertEqual(self.opened(ask(where="window")), [])
        self.assertEqual(self.opened(ask(dialog=50)), [NAME])
        self.assertEqual(self.opened(ask()), [])

    def test_a_look_that_misses_the_session_changes_nothing(self):
        self.opened(ask(where="window"))
        self.assertEqual(self.opened(), [])
        self.assertEqual(self.opened(ask()), [])

    def test_one_that_parked_with_its_question_gets_a_window_when_it_wakes(self):
        self.opened(ask(where="window"))
        self.assertEqual(self.opened(ask(where="parked")), [])
        self.assertEqual(self.opened(ask()), [NAME])

    def test_one_that_the_owner_closed_before_the_park_stays_closed_at_each_wake(self):
        self.assertEqual(self.opened(ask()), [NAME])
        for where in ("window", "none", "parked", "none", "parked", "none"):
            self.assertEqual(self.opened(ask(where=where)), [], where)
        self.assertEqual(self.opened(ask(101)), [NAME])

    def test_one_that_was_opened_here_and_parked_at_once_opens_again(self):
        self.opened(ask())
        self.opened(ask(where="parked"))
        self.assertEqual(self.opened(ask()), [NAME])

    def test_a_terminal_that_hangs_ends_the_pass(self):
        self.command("exec sleep 5")
        with mock.patch.object(attend, "LIMIT", 0.5):
            code, said, _ = self.call(ask(1, name="AC-1"), ask(2, name="AC-2"))
        self.assertEqual((code, said["opened"], list(said["failed"])), (0, [], ["AC-1"]))
        self.command("exit 0")
        self.now += attend.RETRY_MOST - 1
        self.assertEqual(self.opened(ask(1, name="AC-1")), [])
        self.now += 1
        self.assertEqual(self.opened(ask(1, name="AC-1")), ["AC-1"])

    def test_a_command_that_fails_slowly_ends_the_pass_and_waits_long(self):
        self.command("exit 1")
        two = ask(1, name="AC-1"), ask(2, name="AC-2")
        run = attend.subprocess.run

        def slow(took):
            def ran(*args, **more):
                self.now += took
                return run(*args, **more)
            return mock.patch.object(attend.subprocess, "run", ran)

        with slow(attend.SLOW - 1):
            self.assertEqual(self.call(*two)[2], ["AC-1", "AC-2"])
        shutil.rmtree(self.tmp / "config/tmp")
        with slow(attend.SLOW):
            self.assertEqual(self.call(*two)[2], ["AC-1"])
        self.now += attend.RETRY_MOST - 1
        self.assertEqual(self.call(two[0])[2], [])
        self.now += 1
        self.assertEqual(self.call(two[0])[2], ["AC-1"])

    def test_the_oldest_ask_first_and_each_session_by_its_id(self):
        a, b = ask(20, name="AC-1", sid="x"), ask(10, name="AC-2", sid="y")
        self.assertEqual(self.opened(a, b), ["AC-2", "AC-1"])
        self.assertEqual(self.opened({**a, "id": "z"}, b), ["AC-1"])

    def test_nothing_opens_behind_a_locked_screen_and_it_does_after(self):
        self.locked = [True]
        self.assertEqual(self.call(ask()), (0, {"taken": [], "opened": [], "failed": {}, "locked": True}, []))
        self.assertEqual(self.opened(ask()), [NAME])

    def test_a_screen_locked_between_two_windows_stops_the_second(self):
        a, b = ask(1, name="AC-1"), ask(2, name="AC-2")
        self.locked = [False, True]
        self.assertEqual(self.call(a, b), (0, {"taken": [], "opened": ["AC-1"], "failed": {}, "locked": True}, ["AC-1"]))
        self.assertEqual(self.opened(a, b), ["AC-2"])

    def test_one_seen_with_a_window_before_the_lock_does_not_open_after_it(self):
        self.locked = [True]
        self.call(ask(where="window"), ask(name="AC-1"))
        self.assertEqual(self.opened(ask()), [])

    def test_a_failure_never_counts_as_its_window_and_is_tried_ever_later(self):
        self.command("echo the windows do not answer >&2; exit 1")
        self.assertEqual(self.call(ask()), (0, {"taken": [], "opened": [], "failed": {NAME: "the windows do not answer"}, "locked": False}, [NAME]))
        waited, tried = 0, []
        for _ in range(240):  # two hours, a pass each 30 s
            self.now += 30
            waited += 30
            if self.call(ask())[2]:
                tried.append(waited)
                waited = 0
        self.assertEqual(tried[:5], [60, 120, 240, 480, 600])
        self.assertEqual(set(tried[4:]), {600})
        self.command("exit 0")
        self.now += 600
        self.assertEqual(self.opened(ask()), [NAME])
        self.now += 600
        self.assertEqual(self.opened(ask()), [])

    def test_a_new_ask_does_not_wait_for_the_failures_of_the_one_before(self):
        self.command("exit 1")
        self.call(ask(0, dialog=5))
        self.assertEqual(self.call(ask(0, dialog=5))[2], [])
        self.assertEqual(self.call(ask(0, dialog=6))[2], [NAME])

    def test_an_ask_that_got_smaller_or_flips_between_two_times_waits_like_the_one_tried(self):
        self.command("exit 1")
        self.call(ask(100, dialog=50))
        for less in (ask(100), ask(99), ask(0, dialog=50)):
            self.now += 10
            self.assertEqual(self.call(less)[2], [], less)
        # Two coordinators in a handoff, with two times of one question.
        self.assertEqual([len(self.call(ask(at))[2]) for at in (101, 100, 101, 100, 101)], [1, 0, 0, 0, 0])

    def test_when_nobody_can_tell_whether_it_came_it_is_not_served(self):
        with mock.patch.object(attend.window, "look", lambda script, name: None):
            code, said, calls = self.call(ask())
        self.assertEqual((code, said["opened"], list(said["failed"]), len(calls)), (0, [], [NAME], 1))
        self.now += attend.RETRY_MOST - 1
        self.assertEqual(self.call(ask())[2], [])
        self.now += 1
        self.assertEqual(self.opened(ask()), [NAME])

    def test_a_pass_that_is_cut_in_the_middle_of_an_attach_keeps_the_try(self):
        with mock.patch.object(attend, "attach", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.call(ask())
        self.assertEqual(self.call(ask())[2], [])
        self.now += attend.RETRY_MOST
        self.assertEqual(self.opened(ask()), [NAME])

    def test_a_clock_that_was_set_back_does_not_hold_it(self):
        self.command("exit 1")
        self.call(ask())
        self.now -= 86400
        self.assertEqual(len(self.call(ask())[2]), 1)

    def test_a_screen_that_locks_during_failures_and_unlocks_gets_its_window(self):
        self.command("exit 1")
        self.call(ask())
        self.now += 60
        self.locked = [True]
        self.assertEqual(self.call(ask())[1:], ({"taken": [], "opened": [], "failed": {}, "locked": True}, []))
        self.command("exit 0")
        self.assertEqual(self.opened(ask()), [NAME])

    def test_a_window_command_that_ends_well_and_shows_nothing_is_said_and_tried_much_later(self):
        self.shown = "none"
        code, said, calls = self.call(ask())
        self.assertEqual((code, said["opened"], len(calls)), (0, [], 1))
        self.assertIn("no window shows the session", said["failed"][NAME])
        self.now += attend.RETRY_MOST - 1
        self.assertEqual(self.call(ask())[2], [])
        self.now, self.shown = self.now + 1, "ghostty"
        self.assertEqual(self.opened(ask()), [NAME])

    def test_one_that_shows_after_a_failure_is_served(self):
        self.command("exit 1")
        self.call(ask())
        self.now += 600
        self.assertEqual(self.opened(ask(where="window")), [])
        self.assertEqual(self.opened(ask()), [])

    def test_one_that_fails_does_not_stop_the_next(self):
        self.command('[ "$1" != AC-1 ]')
        code, said, calls = self.call(ask(1, name="AC-1"), ask(2, name="AC-2"))
        self.assertEqual((said["opened"], list(said["failed"]), calls), (["AC-2"], ["AC-1"], ["AC-1", "AC-2"]))

    def test_while_another_coordinator_is_at_it_nothing_opens_and_nothing_is_lost(self):
        self.opened(ask(1, name="AC-1"))
        with open(next((self.tmp / "config/tmp").glob("*.lock")), "a") as lock:
            attend.fcntl.flock(lock, attend.fcntl.LOCK_EX)
            self.assertEqual(self.opened(ask()), [])
        self.assertEqual(self.opened(ask()), [NAME])

    def test_without_window_commands_nothing_opens(self):
        self.profile()
        self.assertEqual(self.opened(ask()), [])

    def test_a_kept_file_that_cannot_be_read_starts_anew(self):
        self.opened(ask())
        kept = next((self.tmp / "config/tmp").glob("coordinator-attended-*.json"))
        for text in ("{", "[]", '{"%s": 3}' % NAME):
            kept.write_text(text)
            with self.subTest(text):
                self.assertEqual(self.opened(ask()), [NAME])


class Calls(Base):
    def test_wrong_calls(self):
        for args in ([], ["{"], ["{}"], ["[1]"], ["[]", "[]", "[]"], *[[json.dumps([{**ask(), k: v}])] for k, v in
                     (("id", ""), ("name", 3), ("question", None), ("dialog", True), ("where", ""), ("where", None))]):
            with self.subTest(args), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(attend.main(args), 2)


class Screen(unittest.TestCase):
    def said(self, users):
        r = subprocess.CompletedProcess([], 0, plistlib.dumps({"IOConsoleUsers": users}))
        with mock.patch.object(attend.subprocess, "run", return_value=r):
            return attend.is_locked()

    def test_only_the_lock_of_the_user_at_the_screen_counts(self):
        here, away = {"kCGSSessionOnConsoleKey": True}, {"kCGSSessionOnConsoleKey": False}
        for users, want in (([here], False), ([{**here, "CGSSessionScreenIsLocked": True}], True), ([], False),
                            ([here, {**away, "CGSSessionScreenIsLocked": True}], False), ([{**here, "CGSSessionScreenIsLocked": False}], False)):
            with self.subTest(users):
                self.assertIs(self.said(users), want)

    def test_when_nobody_can_tell_it_is_open(self):
        for r in (subprocess.CompletedProcess([], 1, b""), subprocess.CompletedProcess([], 0, b"<plist"), subprocess.CompletedProcess([], 0, plistlib.dumps([]))):
            with mock.patch.object(attend.subprocess, "run", return_value=r):
                self.assertIs(attend.is_locked(), False)
        with mock.patch.object(attend.subprocess, "run", side_effect=OSError):
            self.assertIs(attend.is_locked(), False)


if __name__ == "__main__":
    unittest.main()
