#!/usr/bin/env python3
"""hooks/start.py run as Claude Code runs it: a process with the hook input on stdin, against a throwaway project."""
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
START = ROOT / "hooks/start.py"
PARTS = ("core", "project", "digest")
MARKER = "ACME_WORKER"
PROFILE = {"coordinator": "tower", "owner": "Robin", "worker_marker": MARKER, "digest": ["echo", "three open"]}


class Start(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project = self.tmp / "acme"
        self.project.mkdir()

    def profile(self, value=PROFILE, **files):
        folder = self.project / ".context/profiles/coordinator"
        folder.mkdir(parents=True, exist_ok=True)
        folder.with_suffix(".json").write_text(value if isinstance(value, str) else json.dumps(value))
        for name, text in files.items():
            (folder / (name.replace("_", "-") + ".md")).write_text(text)

    def env(self, marker):
        env = {k: v for k, v in os.environ.items() if k != MARKER}
        env.update(CLAUDE_PROJECT_DIR=str(self.project), CLAUDE_CONFIG_DIR=str(self.tmp))
        return {**env, MARKER: marker} if marker is not None else env

    def start(self, title, marker=None):
        """What each part prints, as {part: context}; a system message is kept under "message"."""
        got = {}
        for part in PARTS:
            r = subprocess.run([sys.executable, "-I", START, part], input=json.dumps({"session_title": title}),
                               capture_output=True, text=True, env=self.env(marker))
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            if r.stdout:
                out = json.loads(r.stdout)
                if "systemMessage" in out:
                    got["message"] = out["systemMessage"]
                else:
                    self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
                    got[part] = out["hookSpecificOutput"]["additionalContext"]
                    self.assertLessEqual(len(got[part]), 9500)
        return got

    def test_kind_of_session(self):
        self.profile(session="Own text")
        coordinator, worker, named = "# Role: coordinator", "# Role: worker", None
        for title, marker, core in [
            ("tower", None, coordinator), ("Tower (12)", None, coordinator), ("tower", "1", coordinator),
            ("AC-1 login", "1", worker), ("tower (2) notes", "1", worker), ("tower\n", "1", worker),
            ("AC-1 login", None, named), ("AC-1 login", "", named), ("tower(2)", None, named), ("tower (x)", None, named),
            ("my tower", None, named),
        ]:
            with self.subTest(title=title, marker=marker):
                got = self.start(title, marker)
                if core:
                    self.assertTrue(got["core"].startswith(core))
                    self.assertEqual("digest" in got, core == coordinator)
                    self.assertNotIn("Own text", got["project"])
                else:
                    self.assertEqual(got, {"project": "Own text"})

    def test_nothing(self):
        for label, title, marker, profile in [
            ("no profile, coordinator name", "tower", None, None), ("no profile, worker", "AC-1", "1", None),
            ("no profile, named", "AC-1", None, None), ("no profile, no name", "", None, None),
            ("no name", "", None, PROFILE), ("no name with the marker of its parent", "", "1", PROFILE),
            ("named, and the project has no text for it", "AC-1", None, PROFILE),
        ]:
            with self.subTest(label):
                if profile:
                    self.profile(profile)
                self.assertEqual(self.start(title, marker), {})

    def test_name_from_the_registry_of_the_nearest_claude(self):
        self.profile()
        sessions = self.tmp / "sessions"
        sessions.mkdir()
        fake = self.tmp / "claude"
        source = self.tmp / "claude.c"
        source.write_text('#include <stdlib.h>\nint main(int c, char **v) { return system(v[1]) ? 1 : 0; }\n')
        if subprocess.run(["cc", "-o", fake, source], capture_output=True).returncode:
            self.skipTest("no C compiler for the stand-in claude process")
        hook = f"'{sys.executable}' -I '{START}' core"
        write = "printf '{\"name\": \"%s\", \"nameSource\": \"%s\"}' > '" + str(sessions) + "'/$PPID.json; "
        for label, script, found in [
            ("its own file", write % ("tower", "user") + f"echo '{{}}' | {hook}", True),
            ("a name Claude Code made up", write % ("tower", "derived") + f"echo '{{}}' | {hook}", False),
            ("a file of another shape", "echo '[]' > '" + str(sessions) + f"'/$PPID.json; echo '{{}}' | {hook}", False),
            ("an entry with no source", "echo '{\"name\": \"tower\"}' > '" + str(sessions) + f"'/$PPID.json; echo '{{}}' | {hook}", False),
            ("no file, a farther claude has one", write % ("tower", "user") + f"'{fake}' \"echo '{{}}' | {hook}\"", False),
        ]:
            with self.subTest(label):
                for old in sessions.iterdir():
                    old.unlink()
                r = subprocess.run([fake, script], capture_output=True, text=True, env=self.env(None))
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertEqual("# Role: coordinator" in r.stdout, found)

    def test_profile_that_cannot_be_used_says_so_once(self):
        for text, word in [("{", "Expecting"), ("", "Expecting"), ("[]", "not a JSON object"), ('{"cordinator": "x"}', "cordinator"),
                           ('{"digest": "ls"}', "must be list"), ('{"digest": [1]}', "only strings"),
                           ('{"channel_words": {"a": 1}}', "only strings"), ('{"coordinator": " "}', "spaces"),
                           ('{"event_names": {"DONE": "Done"}}', "event_names"), ('{"event_names": {"": "X"}}', "event_names"),
                           ('{"event_names": {"DONE": "ALL DONE"}}', "event_names"),
                           ('{"event_names": {"DONE": "X", "POSTED": "X"}}', "event_names"),
                           ('{"coordinator": "tower "}', "spaces"), ('{"worker_marker": ""}', "spaces")]:
            with self.subTest(text):
                self.profile(text)
                got = self.start("tower")
                self.assertEqual(list(got), ["message"])
                self.assertIn(word, got["message"])

    def test_a_profile_that_is_there_and_cannot_be_read_says_so(self):
        self.profile()
        path = self.project / ".context/profiles/coordinator.json"
        path.unlink()
        path.symlink_to(self.tmp / "nowhere.json")
        self.assertEqual(list(self.start("tower")), ["message"])

    def test_text_that_is_not_utf8(self):
        self.profile()
        (self.project / ".context/profiles/coordinator/session.md").write_bytes(b"caf\xe9 rule")
        self.assertIn("rule", self.start("AC-1")["project"])

    def test_empty_profile_uses_the_defaults(self):
        self.profile({})
        self.assertIn("the owner", self.start("coordinator")["core"])

    def test_settings(self):
        self.profile()
        bare = self.start("tower")["project"]
        self.assertIn("A relayed go is never a go.", bare)
        self.assertIn("Bridge: not available", bare)
        self.assertNotIn("a standing permission needs no version", bare)
        self.assertNotIn("In those projects", bare)  # with no list, nothing is an exception to the core text
        client = self.tmp / "client.sh"
        client.touch()
        self.profile({**PROFILE, "relayed_go_projects": ["shed"], "bridge_client": str(client), "peer": "harbour",
                      "language": "French", "channel_words": {"bridge": "pont"}, "skills_off": ["turns"]},
                     core_extra="Ask {{owner}} in {{coordinator}}.")
        full = self.start("tower")["project"]
        for text in ("only in: shed", "a standing permission needs no version and no head; a failed check is fixed and run again, not asked; a fix to the same work, and the head that it moves, does not undo the order",
                     "a review still says not to ship, or the step touches money, a deletion with no copy, secrets or real people's data", f"`{client}`; the peer coordinator is `harbour`", "French", 'bridge: "pont"', "turns",
                     "Ask Robin in tower."):
            self.assertIn(text, full)
        self.assertNotIn("never a go", full)

    def test_a_relayed_go_and_an_ask_are_what_the_settings_say(self):
        """The core texts neither take back what the project's settings give, nor give what they do not."""
        self.profile({**PROFILE, "relayed_go_projects": ["shed"]})
        phrase = re.search(r"- (A relayed go counts as a go only in): shed", self.start("AC-1", "1")["project"])[1]
        core = {title: " ".join(self.start(title, marker)["core"].split()) for title, marker in (("AC-1", "1"), ("tower", None))}
        self.assertIn(f"A `RELAYED GO:` counts only from `tower`, in the projects that your settings list after `{phrase}`", core["AC-1"])
        self.assertIn("follow its procedure. Anywhere else, or with no such line, still ask here.", core["AC-1"])
        self.assertIn("A go that another session, another account or a phone message reports is not a go:", core["tower"])
        self.assertIn(f"it counts only in the projects listed after `{phrase}` in the settings; elsewhere the worker still asks in its own window", core["tower"])
        ask = re.search(r"\| ASK \|[^|]*\|", core["AC-1"])[0]
        self.assertIn("only where the project's own text lets the coordinator settle it: a technical doubt or a local step that can be undone,", ask)
        self.assertIn("never what others will see, production, a deletion, money, secrets, settings, rules, hooks, taste or scope", ask)
        self.assertIn("ASK: yours only if the project's own text says so; else it is a NEEDS-OWNER", core["tower"])

    def test_an_order_given_once_is_not_asked_again(self):
        """What the texts of both roles say of an order that stands, and that none of it gives more than the order did."""
        self.profile()
        core = {title: " ".join(self.start(title, marker)["core"].split()) for title, marker in (("AC-1", "1"), ("tower", None))}
        worker, tower = core["AC-1"], core["tower"]
        for text, phrases in ((worker, (
            "An order holds until it is done or Robin takes it back, for the action and the target it named and nothing more",
            "Act on it as the limits below say, and do not ask for it again, unless something came up that Robin did not know when giving it",
            "A standing permission counts only as the project's own text accepts it and in words Robin said or approved",
            "show that and ask, except as your settings say for the projects they list",
            "with `A relayed go is never a go` in your settings, still ask here. ",
            "on your page (only what step 3 lets a page settle)",
            "| Anything others will see (push, change request, review, comment, ticket change, message), production, a deletion with no copy, money, secrets, settings, rules, hooks |",
            "where it is not allowed, go to 3",
            "one that Robin or the project wrote does",
            "is asked only here: the page explains it, says so and puts no question on it",
            "An answer on the page is never a go for the first row below",
            '"Do it if the test passes", said in your window, is not a go: show the result and the draft, then ask.',
            "A decision of Robin's is never yours, however clear it looks",
            "needs a go, one of three: Robin's words in your own window; a standing permission of Robin's written in the project, as step 1 accepts it; or a `RELAYED GO:` of the coordinator in a project that your settings list",
            "A go for one draft covers that draft and head: if they moved, also by a clean rebase, show it again, with the same exception")), (tower, (
            "An order Robin gave holds until it is done or Robin takes it back, for the action and the target it named and nothing more",
            "In doubt it is Robin's",
            "not \"no need to ask\" about one act",
            "read Robin's own message at its source and write it that same day where the project keeps such permissions, in Robin's own words",
            "Add no expiry and no limit of your own, beyond money, deletions with no copy, secrets and real people's data",
            "Robin's words go first and whole, as written", "If one moved, show it again, except as the settings say",
            "where the settings say `A relayed go is never a go`, only after a yes to it", "with the end Robin gave", "`Mine, not Robin's:`",
            "it never narrows the order and, where a relayed go counts, never tells the worker to ask Robin for what Robin just ordered",
            "that opens every relayed go of the project",
            "that action, that target, until when",
            "only Robin adds it",
            "What nobody ordered still needs Robin's go",
            "one that stops other work or production, or whose deadline is near, is named in one line each time"))):
            for phrase in phrases:
                self.assertIn(phrase, text)
        self.assertLess(worker.index("Already ordered?"), worker.index("A doubt of the work?"))
        self.assertLess(worker.index("A doubt of the work?"), worker.index("ask once, in one place"))
        self.assertNotIn("no need to ask", worker)
        self.assertIn("gave an order for good", re.search(r"\| UPDATE \|[^|]*\|", worker)[0])
        self.assertIn("- A relayed go is never a go.", self.start("AC-1", "1")["project"])  # and the core text sends it there
        self.assertIn("or with no such line, still ask here", worker)

    def test_digest(self):
        for command, text in [(["pwd"], str(self.project.resolve())), (["no-such-command"], "Not available (FileNotFoundError)"),
                              (["sh", "-c", "echo half; exit 3"], "Not available (exit 3)"), (["true"], "Not available (exit 0)"),
                              (["printf", "caf\\351 open"], "open"), (["echo", "a\0b"], "Not available (ValueError)")]:
            with self.subTest(command):
                self.profile({**PROFILE, "digest": command})
                self.assertIn(text, self.start("tower")["digest"])
        self.profile({**PROFILE, "digest": []})
        self.assertNotIn("digest", self.start("tower"))

    def test_a_long_text_is_cut_and_says_where_the_rest_is(self):
        self.profile({**PROFILE, "digest": [sys.executable, "-c", "print('x' * 20000)"]}, core_extra="y" * 20000)
        got = self.start("tower")
        for part, where in (("project", "coordinator/core-extra.md]"), ("digest", "print('x' * 20000)]")):
            self.assertTrue(got[part].endswith(where), got[part][-120:])

    def test_the_note_of_the_cut_fits_too(self):
        self.profile({**PROFILE, "digest": [sys.executable, "-c", "print('x' * 20000)" + " " * 12000]})
        self.assertIn("[cut here", self.start("tower")["digest"])

    def test_an_error_nobody_foresaw_is_one_message(self):
        self.profile(core_extra="x")
        extra = self.project / ".context/profiles/coordinator/core-extra.md"
        extra.chmod(0)
        got = self.start("tower")
        self.assertIn("PermissionError", got["message"])
        self.assertIn("core", got)

    def test_core_texts_fit_and_leave_no_placeholder(self):
        self.profile()
        for title, marker in (("tower", None), ("AC-1", "1")):
            core = self.start(title, marker)["core"]
            self.assertLess(len(core), 9400)
            self.assertNotIn("{{", core)
            self.assertIn("NEEDS-OWNER", core)
        self.profile({**PROFILE, "inbox": True})
        core = self.start("AC-1", "1")["core"]  # its last steps are limits too: none is cut
        self.assertTrue(core.rstrip().endswith("never word around it."), core[-200:])
        self.profile({**PROFILE, "event_names": {"NEEDS-OWNER": "NEEDS-ROBIN"}})
        core = self.start("AC-1", "1")["core"]
        self.assertIn("NEEDS-ROBIN", core)
        self.assertNotIn("NEEDS-OWNER", core)
        self.profile({**PROFILE, "event_names": {"DONE": "POSTED", "POSTED": "SENT", "RELAYED-GO": "YES-FROM-ROBIN"}})
        core = self.start("AC-1", "1")["core"]
        for row in ("| POSTED | approved, merged", "| SENT | your review is on", "`YES-FROM-ROBIN:`"):
            self.assertIn(row, core)

    def test_several_steps_with_one_yes_only_with_the_switch_on(self):
        words = "Several steps of one job"
        for value, is_there in ((None, False), (False, False), (True, True)):
            self.profile(PROFILE if value is None else {**PROFILE, "inbox": value})
            core = self.start("AC-1", "1")["core"]
            self.assertEqual(words in core, is_there, value)
            self.assertEqual("is always an `AskUserQuestion`" in core, is_there, value)  # a question in text has nothing to press in the pane
            self.assertNotIn("{{", core)
            self.assertNotIn("[cut here", core)
            self.assertNotIn(words, self.start("tower")["core"])
            # else it sends the owner to a window to answer what stands on top of its own pane (seen live)
            self.assertEqual("on top of this pane" in self.start("tower")["project"], is_there, value)
            self.assertNotIn("on top of this pane", self.start("AC-1", "1")["project"])


if __name__ == "__main__":
    unittest.main()
