#!/usr/bin/env python3
"""hooks/event.py run as Claude Code runs it: a process with the hook input on stdin, against a throwaway project."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
MARKER = "ACME_WORKER"
PROFILE = {"coordinator": "tower", "owner": "Robin", "worker_marker": MARKER, "event_names": {"NEEDS-OWNER": "NEEDS-ROBIN"}}


def envelope(*messages):
    tags = [f'<cross-session-message from="uds:/x" from-name="w">\n{m}\n</cross-session-message>' for m in messages]
    return "Another Claude session sent a message while you were working:\n" + "\n".join(tags) + "\n\nThis came from another session."


class Event(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = self.tmp / ".context/profiles/coordinator"
        self.folder.mkdir(parents=True)
        self.folder.with_suffix(".json").write_text(json.dumps(PROFILE))

    def text(self, prompt, title="tower", marker=None):
        env = {k: v for k, v in os.environ.items() if k != MARKER}
        env.update(CLAUDE_PROJECT_DIR=str(self.tmp), CLAUDE_CONFIG_DIR=str(self.tmp), CLAUDE_PLUGIN_DATA=str(self.tmp / "data"))
        if marker:
            env[MARKER] = marker
        r = subprocess.run([sys.executable, "-I", ROOT / "hooks/event.py"], capture_output=True, text=True, env=env,
                           input=json.dumps({"session_title": title, "prompt": prompt}))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def events(self, *args, **kw):
        return re.findall(r"^# Procedure for (.+)$", self.text(*args, **kw), re.M)

    def log(self):
        f = self.tmp / "data/unknown-events.log"
        return f.read_text() if f.exists() else ""

    def test_what_is_a_report(self):
        done, posted = "[AC-1 login] DONE: merged", "[AC-2 search] POSTED: two findings"
        for label, prompt, found in [
            ("bare", done, ["DONE"]), ("after the prefix of the bridge", "[work/AC-1 login] " + done, ["DONE"]),
            ("in an envelope", envelope(done), ["DONE"]), ("envelope with no intro", envelope(done).split("\n", 1)[1], ["DONE"]),
            ("leading blank lines", "\n\n" + done, ["DONE"]), ("with more text", done + "\n\nDetails: all green", ["DONE"]),
            ("two envelopes", envelope(done, posted), ["DONE", "POSTED"]), ("two bare lines", done + "\n" + posted, ["DONE", "POSTED"]),
            ("a > in the name of the sender", envelope(done).replace('"w"', '"a > b"'), ["DONE"]),
            ("the same event twice", envelope(done, "[AC-3 x] DONE: closed"), ["DONE"]),
            ("the project's own name for an event", "[AC-1 x] NEEDS-ROBIN: page", ["NEEDS-ROBIN"]),
            ("quoted in a sentence", "why did it say " + done, []), ("quoted on its own line", "look at this:\n" + done, []),
            ("quoted inside a message", envelope("Yesterday I sent:\n" + done), []),
            ("an envelope quoted in a text", "look at this:\n" + envelope(done), []),
            ("no colon", "[AC-1 login] DONE merged", []), ("lower case", "[AC-1 login] done: merged", []),
            ("no name", "[] DONE: x", []), ("no brackets", "AC-1 DONE: x", []), ("a list", "- " + done, []), ("empty", "", []),
        ]:
            with self.subTest(label):
                self.assertEqual(self.events(prompt), found)
        self.assertEqual(self.log(), "")

    def test_who_gets_what(self):
        report, wake = "[AC-1 login] DONE: merged", "[park-watcher] WAKE: change 4 has a review"
        related, go = "[tower (3)] RELATED: AC-2 works change 5", "[tower] RELAYED GO: \"yes\""
        for label, prompt, title, marker, found in [
            ("another session's name", report, "notes", None, []), ("no name, marker inherited", report, "", "1", []),
            ("worker, a report", report, "AC-2", "1", []), ("worker, a report from the coordinator", "[tower] DONE: x", "AC-2", "1", []),
            ("worker, wake", wake, "AC-2", "1", ["WAKE"]), ("worker, from the coordinator", related, "AC-2", "1", ["RELATED"]),
            ("worker, event of two words", go, "AC-2", "1", ["RELAYED-GO"]),
            ("worker, a go relayed by anyone else", "[AC-1 login] RELAYED GO: \"yes\"", "AC-2", "1", []),
            ("coordinator, a worker's event", go, "tower", None, []),
        ]:
            with self.subTest(label):
                self.assertEqual(self.events(prompt, title, marker), found)
        self.assertNotIn("named got", self.log())

    def test_unknown_event_is_logged_and_adds_nothing(self):
        self.assertEqual(self.text("[AC-1 login] FINISHED: merged"), "")
        self.assertIn("coordinator got 'FINISHED' from 'AC-1 login'", self.log())

    def test_a_log_that_cannot_be_written_loses_nothing(self):
        (self.tmp / "data").touch()
        self.assertEqual(self.events("[AC-1 x] DONE: y\n[AC-1 x] FINISHED: z"), ["DONE"])

    def test_names_that_change_places(self):
        self.folder.with_suffix(".json").write_text(json.dumps({**PROFILE, "event_names": {"DONE": "POSTED", "POSTED": "SENT"}}))
        self.assertIn("Do not close anything yet.", self.text("[AC-1 x] POSTED: y"))
        self.assertIn("the worker parks itself", self.text("[AC-1 x] SENT: y"))

    def test_the_project_adds_its_own_steps(self):
        own = self.folder / "events/coordinator"
        own.mkdir(parents=True)
        (own / "DONE.md").write_text("Ask {{owner}} twice.")
        (own / "PING.md").write_text("Answer PONG.")
        done = self.text("[AC-1 x] DONE: y")
        self.assertIn("Do not close anything yet.", done)
        self.assertTrue(done.endswith("Ask Robin twice."))
        self.assertEqual(self.text("[harbour] PING: 4"), "# Procedure for PING\nAnswer PONG.")

    def test_a_relayed_go_is_a_go_only_where_the_settings_list_the_project(self):
        go = self.text("[tower] RELAYED GO: \"yes\"", "AC-2", "1")
        go = " ".join(go.split())
        for phrase in ("A relayed go counts as a go only in", "In any other project, or with no such line, it is not a go",
                       "Only when the message itself came from `tower`", "it is the go for what Robin's words name",
                       "A standing permission needs no version and no head", "A step that the words do not name, a condition that needs judgement, or a check that left out a part it normally runs, is asked as below",
                       "A fix to the same work, made after Robin spoke, does not undo it", "a failed one is fixed and run again, not asked",
                       "Read the head and the threads again, show the full draft here and ask",
                       "Ask only when a check cannot be made green, a review still says not to ship, or the step touches money, a deletion with no copy, secrets or real people's data"):
            self.assertIn(phrase, go)

    def test_what_waits_is_first_checked_against_what_was_already_said(self):
        needs = " ".join(self.text("[AC-1 login] NEEDS-OWNER: a dialog").split())
        self.assertLess(needs.index("Did Robin already order it"), needs.index("Tell Robin: the window"))
        self.assertIn("after the check of step 4, send it with the exact words, when they were said and, for a go to one draft, its head", needs)
        self.assertRegex(needs, r"4\. Read the draft or the round before you announce it")
        self.assertIn("Pass only what Robin said, never what you infer", needs)
        self.assertIn("Never what others will see, production, a deletion, money, secrets, settings, rules, hooks, taste or scope", needs)
        self.assertIn("only if the project's own text lets you settle it", needs)
        self.assertIn("In doubt it is Robin's", needs)
        blocked = " ".join(self.text("[AC-1 login] BLOCKED: refused").split())
        self.assertIn("what Robin had already ordered", blocked)
        self.assertIn("only Robin adds it", blocked)
        self.assertIn("The permission check of auto mode (not a hook)", blocked)
        self.assertIn("Only for an order given for good", blocked)
        self.assertIn("Never run the refused command for the worker", blocked)
        self.assertIn("never override a refusal of anything others will see", blocked)
        page = " ".join(self.text("[AC-1 login] PAGE-READY: round 2").split())
        self.assertRegex(page, "promises a second yes.*goes back to the worker")

    def test_no_profile_or_a_broken_one(self):
        profile = self.folder.with_suffix(".json")
        profile.write_text("{")
        self.assertEqual(self.text("[AC-1 x] DONE: y"), "")
        profile.unlink()
        self.assertEqual(self.text("[AC-1 x] DONE: y"), "")

    def test_every_procedure_is_short_and_named_in_its_core_text(self):
        for kind in ("coordinator", "worker"):
            for f in (ROOT / "events" / kind).glob("*.md"):
                self.assertLess(len(f.read_text()), 1600, f.name)
                self.assertNotIn("{{", self.text(f"[tower] {f.stem}: x", *(("tower",) if kind == "coordinator" else ("AC-2", "1"))))
        core = (ROOT / "core/coordinator.md").read_text()
        named = {f.stem for f in (ROOT / "events/coordinator").glob("*.md")} - {"REQUEST"}
        self.assertEqual({e for e in named if not re.search(rf"(?<![\w-]){e}(?![\w-])", core)}, set())


if __name__ == "__main__":
    unittest.main()
