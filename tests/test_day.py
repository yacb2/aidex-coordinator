#!/usr/bin/env python3
"""scripts/day.py with the sweep answered by the test and `gh` replaced by a script that writes its arguments."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("day", ROOT / "scripts/day.py")
day = importlib.util.module_from_spec(spec)
spec.loader.exec_module(day)

NOW = 100


def report(event, at=1000, body="a go"):
    return {"event": event, "body": body, "at": at}


def session(name, status="idle", report=None, before=None, owner=None, text="Done.", **more):
    return {"name": name, "status": status, "report": report, "before": before, "ownerAt": owner, "ownerText": "yes" if owner else None,
            "text": text, "textAt": 5000, "updatedAt": 6000, "waitingFor": None, "error": None, "partial": False, **more}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in (".context/profiles", "bin"):
            (self.tmp / d).mkdir(parents=True)
        self.swept = {"sessions": [], "unreadable": []}
        for p in (mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp), "PATH": f"{self.tmp}/bin:/usr/bin:/bin"}),
                  mock.patch.object(day.window, "look", lambda script: self.swept)):
            p.start()
            self.addCleanup(p.stop)
        self.gh({})
        self.profile()

    def profile(self, **value):
        (self.tmp / ".context/profiles/coordinator.json").write_text(json.dumps(
            {"code_owners": ["acme"], "tracker_command": ["true"], **value}))

    def gh(self, answers, end="exit 0"):
        """answers: {a word of the arguments: list of (repo, number, title)}."""
        body = "".join(
            f"""case "$*" in *{word}*) echo '{json.dumps([dict(repository=dict(name=r, nameWithOwner="acme/" + r), number=n, title=t, url=f'https://x/{r}/{n}',
                                                               updatedAt='1970-01-01T00:00:02Z') for r, n, t in rows])}'; exit 0 ;; esac\n"""
            for word, rows in answers.items())
        (self.tmp / "bin/gh").write_text(f'#!/bin/sh\necho "$*" >> "{self.tmp}/gh.log"\n{body}echo "[]"\n{end}\n')
        (self.tmp / "bin/gh").chmod(0o755)

    def out(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(day.main(list(args), now=NOW), code)
        return out.getvalue().rstrip("\n").split("\n")

    def groups(self):
        """{group: [(where, text)]} without the empty ones."""
        d = json.loads("\n".join(self.out("--json")))
        return {g: [(r["where"], r["text"]) for r in rows] for g, rows in d["groups"].items() if rows}, d


class Sessions(Base):
    def test_which_group(self):
        for label, s, group, text in [
            ("asks", session("a", report=report("NEEDS-OWNER")), "owner", "NEEDS-OWNER: a go"),
            ("page", session("a", report=report("PAGE-READY")), "owner", "PAGE-READY: a go"),
            ("behind an update", session("a", report=report("UPDATE", 2000), before=report("NEEDS-OWNER")), "owner", "NEEDS-OWNER: a go"),
            ("parked and asking", session("a", "parked", report=report("NEEDS-OWNER"), waitsOn=["a message"]), "owner", "NEEDS-OWNER: a go"),
            ("written before the ask", session("a", report=report("NEEDS-OWNER"), owner=999), "owner", "NEEDS-OWNER: a go"),
            ("written after it", session("a", report=report("NEEDS-OWNER"), owner=1000), "maybe",
             "NEEDS-OWNER: a go (the owner wrote there after it: yes)"),
            ("a dialog", session("a", "waiting", waitingFor="permission"), "owner", "a dialog is open: permission"),
            ("blocked", session("a", report=report("BLOCKED")), "blocked", "BLOCKED: a go"),
            ("tool", session("a", report=report("NEEDS-TOOL")), "blocked", "NEEDS-TOOL: a go"),
            ("parked", session("a", "parked", report=report("POSTED"), waitsOn=["pr x#1", "a message"]), "others", "parked, waits on pr x#1, a message"),
            ("parked with an error", session("a", "parked", waitsOn=["a message"], error="down"), "others", "parked, waits on a message (error: down)"),
            ("done", session("a", report=report("DONE")), "finished", "a go"),
            ("a question in the text", session("a", text="Shall I **merge?**"), "maybe", "its last text ends in a question: Shall I **merge?**"),
            ("a question answered", session("a", text="Shall I?", owner=5000), None, ""), ("busy", session("a", "busy", text="Why?"), None, ""),
            ("no question", session("a", text="Is it? Yes."), None, ""), ("busy again", session("a", "busy", report=report("DONE")), None, ""),
            ("a question after it is done", session("a", report=report("DONE"), text="Delete it?"), "maybe", "its last text ends in a question: Delete it?"),
            ("a question and a command", session("a", "shell", text='Use "A or `B`?"'), "maybe", 'its last text ends in a question: Use "A or `B`?"'),
            ("in italics", session("a", text="(_ok?_ )"), "maybe", "its last text ends in a question: (_ok?_ )"),
            ("an update", session("a", report=report("UPDATE")), None, ""),
        ]:
            with self.subTest(label):
                self.swept["sessions"] = [s]
                groups, d = self.groups()
                self.assertEqual(groups, {group: [("a", text)]} if group else {})
                self.assertEqual(d["at_work"], [] if group else ["a"])

    def test_one_in_a_terminal_that_is_left_out_is_not_told(self):
        mine = [session("mine", report=report("NEEDS-OWNER"), terminals=["zed"]), session("quiet", text="", terminals=["zed"]), session("editing", status="busy", terminals=["zed"])]
        self.swept["sessions"] = [*mine, session("AC-1", report=report("NEEDS-OWNER"), terminals=["ghostty"])]
        self.assertIn("mine", json.dumps(self.groups()[1]))
        self.profile(leave_out_terminals=["zed"])
        groups, d = self.groups()
        self.assertEqual([where for where, _ in groups["owner"]], ["AC-1"])
        self.assertFalse(any(name in json.dumps(d) for name in ("mine", "quiet", "editing")), d)

    def test_a_session_with_two_things(self):
        for later, group in (("BLOCKED", "blocked"), ("NEEDS-TOOL", "blocked"), ("PAGE-READY", "owner")):
            self.swept["sessions"] = [session("a", report=report(later, 2000, "port 3000"), before=report("NEEDS-OWNER"))]
            rows = [(g, text) for g, found in self.groups()[0].items() for _, text in found]
            self.assertEqual(rows, [("owner", "NEEDS-OWNER: a go"), (group, f"{later}: port 3000")])
        self.swept["sessions"] = [session("a", "parked", text="Which one?", waitsOn=["a message"])]
        self.assertEqual(sorted(self.groups()[0]), ["maybe", "others"])

    def test_a_session_that_could_not_be_read_is_named(self):
        for s in (session("AC-3", partial=True), session("AC-3", text=None), session("AC-3", "parked", text=None, waitsOn=["a message"])):
            self.swept["sessions"] = [s]
            self.assertIn("not looked at: what AC-3 said, it could not be read or it said nothing yet", self.out())
        self.swept["sessions"] = [session("AC-3", text=None, report=report("POSTED"))]
        self.assertNotIn("not looked at", "\n".join(self.out()))

    def test_the_oldest_first_and_the_project_names(self):
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        self.swept["sessions"] = [session("new", report=report("NEEDS-OWNER", 40_000)), session("old", report=report("NEEDS-OWNER", 10_000)),
                                  session("busy one", "busy")]
        self.assertEqual(self.out(), ["Waits on you: 2", "- old (1m ago): NEEDS-ROBIN: a go", "- new (1m ago): NEEDS-ROBIN: a go",
                                      "The rest, 1: busy one"])


class Changes(Base):
    def test_changes_without_a_session(self):
        self.gh({"review-requested": [("shop", 4, "Cart"), ("shop", 40, "Login")], "changes_requested": [("web", 5, "Menu")],
                 "approved": [("web", 6, "Icons")]})
        self.swept["sessions"] = [session("review shop#4", "busy")]
        self.assertEqual(sorted(self.groups()[0]["owner"]), [
            ("shop#40", "your review is asked, no session has it: \"Login\""), ("web#5", "changes were asked for on yours, no session has it: \"Menu\""),
            ("web#6", "yours is approved, no session has it: \"Icons\"")])
        self.assertIn("https://x/web/6", "\n".join(self.out()))

    def test_a_change_that_a_session_names(self):
        self.gh({"review-requested": [("shop", 4, "Cart")]})
        text = "your review is asked, session {} has it, {}: \"Cart\""
        for label, s, listed in [
            ("at work", session("review shop#4", "busy"), None), ("with its owner", session("review acme/Shop#4", "busy"), None),
            ("parked", session("AC-12 shop#4", "parked", waitsOn=["pr acme/shop#4"]), text.format("AC-12 shop#4", "parked")),
            ("done", session("review shop#4", report=report("DONE")), text.format("review shop#4", "idle")),
            ("posted", session("review shop#4", report=report("POSTED")), text.format("review shop#4", "idle")),
            ("a ticket", session("SHOP-4 login", "busy"), "your review is asked, no session has it: \"Cart\""),
            ("another owner", session("review beta/shop#4", "busy"), "your review is asked, no session has it: \"Cart\""),
            ("another number", session("review shop#40", "busy"), "your review is asked, no session has it: \"Cart\""),
            ("another repo", session("review web-shop#4", "busy"), "your review is asked, no session has it: \"Cart\""),
        ]:
            with self.subTest(label):
                self.swept["sessions"] = [s]
                self.assertEqual(self.groups()[0].get("owner", []), [("shop#4", listed)] if listed else [])
        self.swept["sessions"] = [session("review shop#4", report=report("NEEDS-OWNER"))]
        self.assertEqual(self.groups()[0], {"owner": [("review shop#4", "NEEDS-OWNER: a go")]})

    def test_words_of_others_are_quoted(self):
        self.gh({"review-requested": [("shop", 4, 'Say \u001b[1m"ok"')]})
        self.assertEqual(self.groups()[0]["owner"][0][1], 'your review is asked, no session has it: "Say \\u001b[1m\\"ok\\""')

    def test_what_is_asked_of_github(self):
        self.profile(code_owners=["acme", "beta"])
        self.out()
        calls = sorted((self.tmp / "gh.log").read_text().splitlines())
        end = " --state=open --draft=false --owner=acme --owner=beta --json repository,number,title,url,updatedAt --limit 50"
        self.assertEqual(calls, [f"search prs {who}{end}" for who in
                                 ("--author=@me --review=approved", "--author=@me --review=changes_requested", "--review-requested=@me")])

    def test_what_cannot_be_read_is_named(self):
        self.gh({}, end="echo no login >&2; exit 4")
        self.assertEqual(sum("no login" in line for line in self.out()), 3)
        for answer in ("nope", '{"a": 1}', "[1]"):
            (self.tmp / "bin/gh").write_text(f"#!/bin/sh\necho '{answer}'\n")
            self.assertEqual(sum("cannot be read" in line for line in self.out()), 3, answer)
        with mock.patch.object(day, "LIMIT", 1):
            self.gh({"review-requested": [("shop", 4, "Cart")]})
            self.assertIn("not looked at: GitHub, your review is asked: only the first 1 were read", self.out())
        (self.tmp / "bin/gh").unlink()
        self.assertEqual(sum(line.startswith("not looked at: GitHub") for line in self.out()), 3)


class Sources(Base):
    def test_a_quiet_day(self):
        self.assertEqual(self.out(), ["Waits on you: 0"])

    def test_the_tracker(self):
        self.profile(tracker_command=["printf", "AC-1 answer Robin\\n\\n AC-2 decide \\n"])
        self.assertEqual(self.out(), ["Waits on you: 2", "- tracker: \"AC-1 answer Robin\"", "- tracker: \"AC-2 decide\""])
        # A line may start with its time, and a tab.
        self.profile(tracker_command=["printf", "2026-01-05T10:00:00.500Z\\tAC-1 answer\\nyesterday\\tAC-2\\n2026-99-05T10:00:00Z\\tAC-3\\n"])
        rows = json.loads("\n".join(self.out("--json")))["groups"]["owner"]
        self.assertEqual([(r["at"], r["text"]) for r in rows], [(1767607200500, '"AC-1 answer"'), (None, '"yesterday\\tAC-2"'), (None, '"2026-99-05T10:00:00Z\\tAC-3"')])
        self.profile(tracker_command=["sh", "-c", "echo down >&2; exit 1"])
        self.assertIn("not looked at: the tracker: down", self.out())
        self.profile(tracker_command=["sh", "-c", "printf 'caf\\351\\n'; pwd; echo half >&2"])
        self.assertEqual(self.out(), ["Waits on you: 2", "- tracker: \"caf\ufffd\"", f'- tracker: "{self.tmp}"', "not looked at: the tracker, in part: half"])

    def test_nothing_configured_and_no_sweep_are_said(self):
        self.profile(code_owners=[], tracker_command=[])
        self.swept = None
        self.assertEqual(self.out(), ["Waits on you: 0", "not looked at: the sessions: the sweep failed", "not looked at: GitHub: the profile names no code_owners",
                                      "not looked at: the tracker: the profile names no tracker_command"])
        self.assertFalse((self.tmp / "gh.log").exists())
        self.swept = {"sessions": [], "unreadable": [42]}
        self.assertIn("not looked at: the live session with pid 42", self.out())

    def test_the_app_answers_alone(self):
        self.profile(day_command=["sh", "-c", 'echo "app: $*"', "x"])
        self.assertEqual(self.out("--json"), ["app: --json"])
        self.assertFalse((self.tmp / "gh.log").exists())

    def test_an_app_that_fails_is_said_and_the_list_comes_anyway(self):
        self.swept["sessions"] = [session("a", report=report("NEEDS-OWNER"))]
        for body, why in [("echo closed >&2; exit 1", "closed"), ("exit 3", "exit 3"), ("true", "it said nothing")]:
            with self.subTest(body):
                self.profile(day_command=["sh", "-c", body])
                out = self.out()
                self.assertEqual((out[0], out[-1]), ("Waits on you: 1", f"not looked at: the app, so its reminders are missing here: {why}"))

    def test_a_wrong_call_or_profile(self):
        self.assertIn("usage", self.out("today", code=2)[0])
        self.profile(day_command="now")
        self.assertIn("must be list", self.out(code=1)[0])
        (self.tmp / ".context/profiles/coordinator.json").unlink()
        self.assertIn("no profile", self.out(code=1)[0])


if __name__ == "__main__":
    unittest.main()
