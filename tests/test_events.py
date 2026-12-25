#!/usr/bin/env python3
"""scripts/events.py against a fake gh and a fake ticket_command: what of the targets of a park is new."""
import importlib.util
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("events", ROOT / "scripts/events.py")
events = importlib.util.module_from_spec(spec)
spec.loader.exec_module(events)

SINCE = "2026-12-24T11:00:00Z"
OLD, NEW = "2026-12-24T10:00:00Z", "2026-12-24T11:00:01Z"


def user(login, kind="User"):
    return {"login": login, "type": kind}


class Host:
    """What the code host and the ticket command answer."""

    def __init__(self):
        self.state, self.draft, self.head, self.committed = "open", False, "aaa", OLD
        self.reviews, self.review_comments, self.issue_comments = [], [], []
        self.patches = {"aaa": "@@ -1,2 +1,2 @@\n+x", "bbb": "@@ -9,2 +9,2 @@\n+x", "ccc": "@@ -1,2 +1,2 @@\n+y"}
        self.tickets, self.fail, self.calls, self.files = (0, ""), "", [], 1

    def __call__(self, argv, cwd, env):
        self.calls.append((argv, cwd, env))
        if argv[0] == "tickets":
            return (*self.tickets, "tracker down" if self.tickets[0] else "")
        path = next(a for a in argv[2:] if not a.startswith("-"))
        if self.fail and self.fail in path:
            return 1, "", "HTTP 404\nnot found"
        if path == "user":
            return 0, "robin\n", ""
        if "/compare/" in path:
            sha = path.rsplit("...", 1)[1]
            return 0, json.dumps({"files": [{"filename": "a.py", "status": "modified", "patch": self.patches[sha]}] * self.files}), ""
        if path.endswith("/reviews"):
            return 0, json.dumps(self.reviews), ""
        if path.endswith("/pulls/40/comments"):
            return 0, json.dumps(self.review_comments), ""
        if path.endswith("/issues/40/comments"):  # two pages, as --paginate writes them
            return 0, json.dumps(self.issue_comments[:1]) + json.dumps(self.issue_comments[1:]), ""
        if "/commits/" in path:
            return 0, json.dumps({"commit": {"committer": {"date": self.committed}}}), ""
        return 0, json.dumps({"state": self.state, "merged": False, "draft": self.draft, "head": {"sha": self.head},
                              "base": {"ref": "main"}, "merged_at": None, "closed_at": None}), ""


class Base(unittest.TestCase):
    targets = [["pr", "acme/shop#40"]]

    def setUp(self):
        self.host = Host()
        self.profile = {"ticket_command": ["tickets", "--x"]}
        self.record = {"targets": self.targets, "since": SINCE, "parkedAt": "p1"}

    now = events.sweep.as_ms("2026-12-24T12:00:00Z") / 1000

    def partial(self, kept=None):
        return events.read(self.record, self.profile, "/proj", {"A": "1"}, kept or {}, self.host, self.now)

    def read(self, kept=None):
        found, snapshot, errors = self.partial(kept)
        if errors:
            raise events.Failed("; ".join(errors))
        return found, snapshot


class Changes(Base):
    def test_nothing_newer_than_since(self):
        self.host.reviews = [{"id": 1, "user": user("ana"), "state": "APPROVED", "submitted_at": SINCE}]
        self.host.committed = SINCE
        found, snapshot = self.read()
        self.assertEqual(found, [], "an event at the very time of since was read")
        self.assertEqual(snapshot["parkedAt"], "p1")
        self.assertEqual(self.host.calls[0][2], {"A": "1"})

    def test_each_kind_newer_than_since(self):
        self.host.reviews = [{"id": 1, "user": user("ana"), "state": "APPROVED", "submitted_at": NEW}]
        self.host.review_comments = [{"id": 2, "user": user("ana"), "path": "src/a.py", "created_at": NEW}]
        self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "one", "created_at": NEW},
                                    {"id": 4, "user": user("leo"), "body": "two", "created_at": NEW}]
        found, _ = self.read()
        self.assertEqual(found, [
            ("review", "1", "ana", "APPROVED", "acme/shop#40", NEW), ("review_comment", "2", "ana", "src/a.py", "acme/shop#40", NEW),
            ("issue_comment", "3", "ana", "one", "acme/shop#40", NEW), ("issue_comment", "4", "leo", "two", "acme/shop#40", NEW)])

    def test_times_are_compared_in_whole_seconds(self):
        self.record["since"] = "2026-12-24T11:00:00.400Z"
        for at, new in (("2026-12-24T11:00:00Z", False), ("2026-12-24T11:00:00.900Z", False), ("2026-12-24T11:00:01Z", True)):
            with self.subTest(at=at):
                self.host.committed = at
                self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "x", "created_at": at}]
                self.assertEqual([e[0] for e in self.read()[0]], ["state", "issue_comment"] if new else [])

    def test_the_time_of_an_event_is_one_that_park_takes_as_since(self):
        self.host.committed = "2026-12-24T12:00:01.500+01:00"
        self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "x", "created_at": "2026-12-24T11:00:01.700Z"}]
        self.assertEqual([e[5] for e in self.read()[0]], [NEW, NEW])

    def test_bots_and_the_running_account_are_ignored(self):
        self.host.issue_comments = [{"id": n, "user": who, "body": "x", "created_at": NEW} for n, who in enumerate(
            [user("robin"), user("ci", "Bot"), user("lint[bot]"), user("robin-2")])]
        self.assertEqual([e[2] for e in self.read()[0]], ["robin-2"])

    def test_one_that_was_seen_is_not_new(self):
        self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "x", "created_at": NEW}]
        _, snapshot = self.read()
        self.assertEqual(self.read(snapshot)[0], [])

    def test_a_state_counts_when_it_differs_from_the_one_kept(self):
        self.host.draft = True
        found, snapshot = self.read()
        self.assertEqual(found, [])
        self.host.draft = False  # ready for review: no time moves
        self.assertEqual(self.read(snapshot)[0], [("state", "open draft=false head=aaa", "", "", "acme/shop#40", OLD)])

    def test_a_state_with_none_kept_counts_when_newer(self):
        self.host.committed = NEW
        self.assertEqual([e[0] for e in self.read()[0]], ["state"])

    def test_a_state_time_later_than_now_is_no_time(self):
        for at, found in (("2026-12-24T12:00:00Z", [("state", "2026-12-24T12:00:00Z")]), ("2026-12-24T12:00:01Z", [])):
            with self.subTest(at=at):
                self.host.committed = at
                events_, snapshot = self.read()
                self.assertEqual([(e[0], e[5]) for e in events_], found)
        self.host.draft = True
        self.assertEqual([(e[0], e[5]) for e in self.read(snapshot)[0]], [("state", "")])

    def test_a_future_commit_does_not_blank_the_time_of_a_merge(self):
        real = self.host.__call__

        def merged(argv, cwd, env):
            code, out, error = real(argv, cwd, env)
            if argv[-1].endswith("/pulls/40"):
                out = json.dumps({**json.loads(out), "merged": True, "merged_at": NEW})
            return code, out, error
        self.host.committed = "2027-01-01T00:00:00Z"
        found = events.read(self.record, self.profile, "/proj", {}, {}, merged, self.now)[0]
        self.assertEqual([e[5] for e in found], [NEW])

    def test_one_unreadable_change_does_not_silence_the_others(self):
        self.record["targets"] = [["pr", "acme/shop#40"], ["pr", "acme/shop#41"], ["branch", "x"]]
        self.host.fail = "/pulls/41"
        self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "x", "created_at": NEW}]
        kept = {"states": {"acme/shop#41": ["open", "", ""]}, "seen": [["review", "9", "acme/shop#41"], ["review", "8", "acme/shop#40"]]}
        found, snapshot, errors = self.partial(kept)
        self.assertEqual([e[4] for e in found], ["acme/shop#40"])
        self.assertEqual(len(errors), 2)
        self.assertIn("acme/shop#41", " ".join(errors))
        self.assertEqual(snapshot["states"]["acme/shop#41"], ["open", "", ""])
        self.assertIn(["review", "9", "acme/shop#41"], snapshot["seen"])
        self.assertNotIn(["review", "8", "acme/shop#40"], snapshot["seen"])

    def test_what_was_kept_of_a_target_that_fails_stays(self):
        states = {"acme/shop#40": ["open draft=false head=aaa", "", ""], "AC-12": ["Review", "", ""], "AC-13": ["Open", "", ""]}
        kept = {"states": states, "seen": []}
        self.record["targets"] = [["pr", "acme/shop#40"], ["ticket", "AC-12"], ["ticket", "AC-13"]]
        for label, fail, tickets, lost in (("the account", "user", (1, ""), ["AC-12", "AC-13", "acme/shop#40"]),
                                           ("one ticket", "", (0, f"state\tReview\t\t\tAC-12\t{OLD}\n"), ["AC-13"])):
            with self.subTest(label):
                self.host.fail, self.host.tickets = fail, tickets
                _, snapshot, errors = self.partial(kept)
                self.assertTrue(errors)
                self.assertEqual({t: snapshot["states"].get(t) for t in lost}, {t: kept["states"][t] for t in lost})

    def test_a_push_that_only_rebases_is_no_event(self):
        _, snapshot = self.read()
        self.host.head, self.host.committed = "bbb", NEW
        found, after = self.read(snapshot)
        self.assertEqual(found, [])
        self.assertEqual(after["states"]["acme/shop#40"][0], "open draft=false head=bbb")

    def test_what_is_more_than_a_rebase_is_an_event(self):
        _, snapshot = self.read()
        for label, change in [("another diff", {"head": "ccc"}), ("rebased and made a draft", {"head": "bbb", "draft": True}),
                              ("rebased, the compare fails", {"head": "bbb", "fail": "/compare/"})]:
            with self.subTest(label):
                self.host = Host()
                vars(self.host).update(change)
                self.assertEqual([e[0] for e in self.read(snapshot)[0]], ["state"])

    def test_a_diff_too_long_to_be_compared_is_an_event(self):
        _, snapshot = self.read()
        self.host.head, self.host.files = "bbb", events.FILES
        self.assertEqual([e[0] for e in self.read(snapshot)[0]], ["state"])
        self.host.files = events.FILES - 1
        self.assertEqual(self.read(snapshot)[0], [])

    def test_the_snapshot_of_another_park_says_nothing(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "s1.seen"
        self.addCleanup(shutil.rmtree, path.parent)
        ours = '{"parkedAt": "p1"}'
        for content, parked_at, expected in ((ours, "p1", {"parkedAt": "p1"}), (ours, "p2", {}), ("{", "p1", {})):
            path.write_text(content)
            self.assertEqual(events.kept(path, parked_at), expected)

    def test_a_rebase_beside_a_comment_keeps_both(self):
        _, snapshot = self.read()
        self.host.head = "bbb"
        self.host.issue_comments = [{"id": 3, "user": user("ana"), "body": "x", "created_at": NEW}]
        self.assertEqual([e[0] for e in self.read(snapshot)[0]], ["state", "issue_comment"])

    def test_what_others_write_cannot_forge_a_line_or_a_field(self):
        self.host.review_comments = [{"id": 2, "user": user("a\tna"), "path": "a.py\nstate\tmerged\u2028x\x1b", "created_at": NEW}]
        self.host.issue_comments = [{"id": 3, "user": user("u" * 500), "body": "b\r\n" * 500, "created_at": NEW}]
        found = self.read()[0]
        for event in found:
            self.assertEqual(len(event), 6)
            for field in event:
                self.assertEqual(field.splitlines() or [""], [field])
                self.assertFalse(any(c < " " or c == "\x7f" for c in field), repr(field))
        self.assertEqual(found[0][2:4], ("a na", "a.py state merged x"))
        self.assertLessEqual(max(len(found[1][2]), len(found[1][3])), 200)

    def test_a_read_that_fails_says_why(self):
        for part in ("user", "/pulls/40", "/reviews", "/pulls/40/comments", "/issues/40/comments", "/commits/"):
            with self.subTest(part):
                self.host.fail = part
                with self.assertRaisesRegex(events.Failed, "HTTP 404 not found"):
                    self.read()

    def test_an_answer_of_another_shape_is_a_failed_read(self):
        for answer in ({"message": "rate limit"}, {}):
            self.host.reviews = answer
            with self.subTest(answer=answer), self.assertRaises(events.Failed):
                self.read()

    def test_a_target_that_is_none_is_a_failed_read(self):
        for kind, value in (("pr", "acme/shop"), ("branch", "acme/shop#40")):
            self.record["targets"] = [[kind, value]]
            with self.subTest(value), self.assertRaises(events.Failed):
                self.read()


class Tickets(Base):
    targets = [["ticket", "AC-12"], ["ticket", "AC-13"]]
    states = "state\tReview\t\t\tAC-12\t{0}\nstate\tOpen\t\t\tAC-13\t\n".format(OLD)

    def test_the_call_and_its_events(self):
        self.host.tickets = (0, self.states + f"issue_comment\t7\tana\thello\tAC-13\t{NEW}\nissue_comment\t6\tana\told\tAC-13\t{SINCE}\n")
        found, snapshot = self.read()
        self.assertEqual(found, [("issue_comment", "7", "ana", "hello", "AC-13", NEW)])
        self.assertEqual(self.host.calls, [(["tickets", "--x", "AC-12", "AC-13", "since", SINCE], "/proj", {"A": "1"})])
        self.host.tickets = (0, self.states.replace("Review", "Done"))
        self.assertEqual([e[1] for e in self.read(snapshot)[0]], ["Done"])

    def test_a_line_that_is_not_one_of_an_event_fails_the_read(self):
        good = f"issue_comment\t7\tana\thello\tAC-13\t{NEW}\n"
        for label, out in [
            ("five fields", self.states + "issue_comment\t7\tana\thello\tAC-13\n"), ("seven", self.states + good.replace("hello", "a\tb")),
            ("a newline in a field", self.states + good.replace("hello", "a\nb")),
            ("kind", self.states + good.replace("issue_comment", "created")),
            ("capitals", self.states + good.replace("issue_comment", "State")),
            ("target not asked", self.states + good.replace("AC-13", "AC-14")),
            ("no time", self.states + good.replace(NEW, "")), ("a time that is none", self.states + good.replace(NEW, "soon")),
            ("no state line for a target", "state\tReview\t\t\tAC-12\t\n" + good), ("two states of one", self.states + self.states),
            ("nothing at all", ""),
        ]:
            with self.subTest(label):
                self.host.tickets = (0, out)
                with self.assertRaises(events.Failed):
                    self.read()

    def test_a_ticket_without_its_state_line_fails_alone(self):
        comments = "".join(f"issue_comment\t{n}\tana\tx\t{key}\t{NEW}\n" for n, key in ((7, "AC-12"), (8, "AC-13")))
        self.host.tickets = (0, "state\tOpen\t\t\tAC-12\t\n" + comments)
        found, snapshot, errors = self.partial()
        self.assertEqual(([e[1] for e in found], len(errors), list(snapshot["states"])), (["7"], 1, ["AC-12"]))
        self.assertIn("AC-13", errors[0])

    def test_the_fields_of_the_command_are_cleaned_and_cut(self):
        self.host.tickets = (0, self.states + f"issue_comment\t7\ta\x1bna\t{'w' * 900}\rz\tAC-13\t{NEW}\r\n")
        event = self.read()[0][0]
        self.assertEqual((event[2], len(event[3]), event[5]), ("a na", 200, NEW))

    def test_a_command_that_fails_or_is_missing(self):
        self.host.tickets = (1, "")
        with self.assertRaisesRegex(events.Failed, "tracker down"):
            self.read()
        self.profile = {"ticket_command": []}
        with self.assertRaisesRegex(events.Failed, "names no 'ticket_command'"):
            self.read()


class Command(unittest.TestCase):
    def test_a_program_that_is_not_there_or_takes_too_long(self):
        self.assertEqual(events.command(["/nowhere/x"], None, None)[0], -1)
        limit, events.LIMIT = events.LIMIT, 0.05
        self.addCleanup(setattr, events, "LIMIT", limit)
        code, _, error = events.command(["sleep", "1"], None, None)
        self.assertEqual(code, -1)
        self.assertIn("timed out", error)


if __name__ == "__main__":
    unittest.main()
