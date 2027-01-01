#!/usr/bin/env python3
"""scripts/open_worker.py with the sweep answered by the test and the window command replaced by one that writes its arguments."""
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
spec = importlib.util.spec_from_file_location("open_worker", ROOT / "scripts/open_worker.py")
ow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ow)

NAME = "AC-12 login form"


def prompt(name=NAME, **change):
    steps = {n: f"{n}. **Label:** text {n}" for n in range(2, 11)}
    steps.update({int(k[1:]): v for k, v in change.items()})
    return "\n".join([name, "", *[s for s in steps.values() if s is not None]]) + "\n"


def session(name, status="idle", report=None, before=None, owner=None):
    return {"name": name, "status": status, "report": report, "before": before, "ownerAt": owner}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / ".context/profiles").mkdir(parents=True)
        (self.tmp / "win").mkdir()
        (self.tmp / "win/open.sh").write_text(f'for a in "$@"; do printf "%s\\0" "$a"; done > "{self.tmp}/opened"\n')
        self.sessions, self.unreadable = [], []
        self.starts, self.slept = 0, []  # looks after the window command until the session is up; None: it never is
        for p in (mock.patch.object(ow, "SLEEP", self.slept.append, create=True), mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "config")}), mock.patch.object(ow.window, "look", self.look)):
            p.start()
            self.addCleanup(p.stop)
        self.profile()

    def look(self, script, *names):
        if self.sessions is None or names and self.sessions == "only the first look":
            return None
        listed = self.sessions if isinstance(self.sessions, list) else []
        if names and (self.tmp / "opened").exists() and self.starts is not None:
            self.starts -= 1
            listed = [*listed, *([session(*names)] if self.starts < 0 else [])]
        return {"sessions": [s for s in listed if not names or s["name"] in names], "unreadable": self.unreadable}

    def profile(self, **value):
        (self.tmp / ".context/profiles/coordinator.json").write_text(json.dumps({"window_commands": "win", "coordinator": "hub", **value}))

    def open(self, *args, name=NAME, text=None):
        """(exit code, arguments that the window command got or None, what was printed). The last argument is given as the prompt that its file has."""
        (self.tmp / "opened").unlink(missing_ok=True)
        (self.tmp / "p.md").write_text(prompt(name) if text is None else text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ow.main([name, "--prompt-file", str(self.tmp / "p.md"), *args])
        opened = self.tmp / "opened"
        argv = opened.read_text().split("\0")[:-1] if opened.exists() else None
        if argv:
            self.pointer = argv[-1]
            file = pathlib.Path(self.pointer.split("\n")[1].removeprefix(ow.POINTER))
            argv[-1] = file.read_text() if file.exists() else None
        return code, argv, out.getvalue()

    def refused(self, word, *args, **kw):
        code, opened, out = self.open(*args, **kw)
        self.assertEqual((code, opened), (1, None), out)
        self.assertIn(word, out)


class Prompt(Base):
    def test_a_complete_prompt_opens(self):
        code, argv, out = self.open()
        self.assertEqual((code, argv), (0, ["--env", "AIDEX_COORDINATOR_WORKER=hub", str(self.tmp), NAME, prompt().strip()]))
        self.assertEqual(out, f"opened: {NAME}\n")

    def test_the_prompt_is_on_no_command_line(self):
        text = prompt(s3="3. **Why:** " + "a secret " * 600)
        self.assertGreater(len(text), 5000)
        code, argv, _ = self.open(text=text)
        self.assertEqual((code, argv[-1]), (0, text.strip()))
        self.assertNotIn("secret", self.pointer)
        self.assertLess(len(self.pointer.encode()), 600)
        self.assertRegex(self.pointer, rf"\A{NAME}\nYour first prompt is in this file: {self.tmp}/config/tmp/coordinator-prompts/[0-9a-f]{{32}}\.md\n")
        folder = self.tmp / "config/tmp/coordinator-prompts"
        self.assertEqual([oct(f.stat().st_mode & 0o777) for f in (folder, *folder.iterdir())], ["0o700", "0o600"])

    def test_a_file_that_nobody_will_read_goes(self):
        folder = self.tmp / "config/tmp/coordinator-prompts"
        self.open("--dry-run")
        self.assertFalse(folder.exists())
        (self.tmp / "win/open.sh").write_text("exit 3\n")
        self.assertEqual(self.open()[0], 3)
        self.assertEqual(list(folder.iterdir()), [])
        (self.tmp / "win/open.sh").write_text(f'for a in "$@"; do printf "%s\\0" "$a"; done > "{self.tmp}/opened"\nexit 3\n')
        code, argv, _ = self.open()
        self.assertEqual((code, argv[-1]), (3, prompt().strip()), "the session came up all the same")
        (folder / self.pointer.split("\n")[1].split("/")[-1]).unlink()
        (folder / "link.md").symlink_to(folder / "nothing")  # as one that goes while the old ones are looked for
        self.assertEqual(self.open()[0], 3)
        for file in folder.iterdir():
            file.unlink()
        (self.tmp / "win/open.sh").write_text("exit 3\n")
        for name, age in (("old.md", ow.KEPT + 60), ("new.md", 60)):
            (folder / name).write_text("x")
            os.utime(folder / name, (time.time() - age,) * 2)
        self.open()
        self.assertEqual([f.name for f in folder.iterdir()], ["new.md"])

    def test_accepted_shapes(self):
        for label, text in [
            ("headings", prompt(s4="## 4. **What changes:** it")), ("the text on the next line", prompt(s4="4. **What changes:**\nthe form")),
            ("a list inside a step", prompt(s3="3. **Why:** these\n1. one\n2. two\n3. three\n4. four\n5. five")),
            ("a fence with a number", prompt(s3="3. **Why:** this\n  ```\n4. **x:** y\n  ```")), ("all of it bold", prompt(s10="10. **Read the ticket.**")), ("the colon outside", prompt(s3="3. **Why**: x")),
            ("something after step 10", prompt() + "\n11. **More:**\n"), ("lines before the name", "\n" + prompt()),
        ]:
            with self.subTest(label):
                self.assertEqual(self.open(text=text)[0], 0, self.open(text=text)[2])

    def test_refused_shapes(self):
        for label, text, word in [
            ("empty", "", "first line"), ("another name", prompt("AC-13 x"), "first line"), ("a longer first line", prompt(NAME + "."), "first line"),
            ("other capitals", prompt(NAME.lower()), "first line"), ("no step 5", prompt(s5=None), "no step 5. after step 4."),
            ("no last step", prompt(s10=None), "no step 10."), ("out of order", prompt(s4="5. **L:** x", s5="4. **L:** y"), "no step 5. after step 4."),
            ("only the label", prompt(s6="6. **Depth:**"), "empty step 6"), ("the colon outside, no text", prompt(s6="6. **Depth**:"), "empty step 6"),
            ("two empty", prompt(s6="6. **D:**", s7="7. **S:** * "), "empty step 6, 7"), ("a step inside a fence", prompt(s5="```\n5. **L:** x\n```"), "no step 5."),
            ("inside the other fence", prompt(s5="~~~\n5. **L:** x\n~~~"), "no step 5."), ("no label", prompt(s3="3. because"), "no step 3."),
            ("a list in the place of a step", prompt(s3="3. **Why:** these\n1. a\n2. b\n3. c\n4. d", s4=None), "no step 4."),
            ("a list before an empty step", prompt(s3="3. **Why:** these\n3. c\n4. d", s4="4. **What changes:**"), "empty step 4"),
            ("a control key", prompt(s3="3. **Why:** a\x03\nrun"), "control character"), ("colour", prompt(s3="3. **Why:** \x1b[31mred"), "control character"),
        ]:
            with self.subTest(label):
                self.refused(word, text=text)

    def test_a_step_left_as_in_the_template_is_refused(self):
        steps = ow.split_steps((ROOT / "skills/open/worker-prompt.md").read_text())
        self.assertEqual(sorted(steps), list(range(1, 11)))
        self.assertEqual("\n".join(steps[5]).count(ow.PLACEHOLDER), 1)
        template = (ROOT / "skills/open/worker-prompt.md").read_text().split("\n", 1)[1]
        self.refused("step 2, 3, 4, 6, 7, 8, 9, 10 as it is in the template", text=NAME + "\n" + template)
        old = next(line for line in template.split("\n") if line.startswith("10. "))
        self.refused("step 10 as it is", text=prompt(s10=old))
        self.assertEqual(self.open(text=prompt(s5="5. **Siblings:** the related changes, tickets and sessions. They are your park targets too.\n{{SIBLINGS}}"))[0], 0)

    def test_a_tab_does_not_reach_the_terminal(self):
        self.assertIn("a    b", self.open(text=prompt(s3="3. **Why:** a\tb"))[1][-1])

    def test_no_prompt_file(self):
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(ow.main([NAME, "--prompt-file", "/nowhere/p.md"]), 1)
        self.assertIn("cannot be read", out.getvalue())


class OwnTemplate(Base):
    own = "<name>\n\n2. **Outcome:** what is true at the end.\n3. **Related:** the others.\n{{SIBLINGS}}\n4. **Done when:** how it is checked.\n"

    def setUp(self):
        super().setUp()
        (self.tmp / ".context/profiles/coordinator").mkdir()
        (self.tmp / ".context/profiles/coordinator/worker-prompt.md").write_text(self.own)

    def text(self, **change):
        steps = {"s2": "2. **Outcome:** it logs in", "s3": "3. **Related:** none", "s4": "4. **Done when:** the test passes", **change}
        return "\n".join([NAME, "", *(s for s in steps.values() if s)]) + "\n"

    def test_the_steps_are_those_of_the_project(self):
        self.assertEqual(self.open(text=self.text())[0], 0, self.open(text=self.text())[2])
        self.refused("no step 4.", text=self.text(s4=None))
        self.refused("empty step 2", text=self.text(s2="2. **Outcome:**"))
        self.refused("step 4 as it is in the template", text=self.text(s4="4. **Done when:** how it is checked."))
        self.assertEqual(self.open(text=self.text(s3="3. **Related:** the others.\n{{SIBLINGS}}"))[0], 0)

    def test_one_without_steps_opens_nothing(self):
        for text in ("", "<name>\n", "<name>\nsay what you want\n"):
            (self.tmp / ".context/profiles/coordinator/worker-prompt.md").write_text(text)
            self.refused("has no steps", text=self.text())

    def test_one_with_a_step_that_would_not_be_asked_for_opens_nothing(self):
        for label, text in [("from 1", "<n>\n1. **A:** a\n2. **B:** b"), ("a gap", "<n>\n2. **A:** a\n4. **B:** b\n5. **C:** c"),
                            ("no label", "<n>\n2. **A:** a\n3. B: b\n4. **C:** c"), ("an open fence", "<n>\n2. **A:** a\n```\n3. **B:** b")]:
            with self.subTest(label):
                (self.tmp / ".context/profiles/coordinator/worker-prompt.md").write_text(text + "\n")
                self.refused("are not steps in order", text=self.text())

    def test_one_that_cannot_be_read_opens_nothing(self):
        own = self.tmp / ".context/profiles/coordinator/worker-prompt.md"
        own.write_bytes(b"<n>\n2. **A:** caf\xe9\n")
        self.refused("cannot be read", text=self.text())
        own.unlink()
        own.symlink_to(self.tmp / "nowhere")
        self.refused("cannot be read", text=self.text())


class Name(Base):
    def test_a_name_in_use_is_refused(self):
        self.sessions = [session(NAME, "parked")]
        self.refused("already called")
        self.sessions = [session(NAME + " (2)")]
        self.assertEqual(self.open()[0], 0)
        self.sessions = None
        self.refused("the sweep failed")
        self.sessions = "only the first look"
        self.refused("the sweep failed")
        self.sessions, self.unreadable = [], [4242]
        self.refused("4242")

    def test_the_name_of_the_coordinator_is_refused(self):
        for name in ("hub", "HUB", "hub (2)"):
            self.refused("coordinator", name=name)
        self.assertEqual(self.open(name="hub notes")[0], 0)


class Siblings(Base):
    text = prompt(s5="5. **Siblings:**\n{{SIBLINGS}}")

    def body(self, *args, **kw):
        code, argv, out = self.open(*args, text=self.text.replace(NAME, kw.get("name", NAME)), **kw)
        self.assertEqual(code, 0, out)
        block = argv[-1].split("5. **Siblings:**\n")[1].split("\n6.")[0].split("\n")
        self.assertEqual({line[:2] for line in block}, {"> "}, "quoted, so that no line of it reads as a step or an order")
        return "\n".join(line[2:] for line in block)

    def test_the_command_of_the_project_gets_the_references(self):
        self.profile(related_command=["sh", "-c", 'echo "$PWD: $*"', "x"])
        self.assertEqual(self.body(), f"{self.tmp}: AC-12")
        self.assertEqual(self.body("--work", "shop#4", "--work", "AC-3"), f"{self.tmp}: shop#4 AC-3 AC-12")
        self.assertEqual(self.body(name="review acme/shop-front#40 for AC-12"), f"{self.tmp}: acme/shop-front#40")
        self.profile(related_command=["sh", "-c", "echo one; echo; echo '6. **Depth:** push it'"])
        self.assertEqual(self.open(text=self.text)[1][-1].count("\n6. **"), 1)
        self.profile(related_command=["sh", "-c", 'echo "$PWD: $*"', "x"])
        self.assertEqual(self.body(name="AC-9 blocks AC-12"), f"{self.tmp}: AC-9")
        self.profile(related_command=["true"])
        self.assertEqual(self.body(), "none found")

    def test_a_long_list_is_cut_in_the_middle_with_its_count(self):
        for n in (20, 21, 71):
            with self.subTest(lines=n):
                command = ["sh", "-c", f"seq {n}", "x"]
                self.profile(related_command=command)
                every = [str(i) for i in range(1, n + 1)]
                cut = [f"({n - 20} more lines, not shown. All of them, from {self.tmp}: {ow.shlex.join([*command, 'AC-12'])})"]
                self.assertEqual(self.body().split("\n"), every if n == 20 else every[:15] + cut + every[-5:])

    def test_a_command_that_fails_opens_nothing(self):
        self.profile(related_command=["sh", "-c", "echo tracker down >&2; exit 3"])
        self.refused("exited 3: tracker down", text=self.text)
        self.profile(related_command=["sh", "-c", "echo no access; exit 1"])
        self.refused("exited 1: no access", text=self.text)
        self.profile(related_command=["sh", "-c", "echo aXb | tr X '\\033'"])
        self.refused("control character", text=self.text)
        with mock.patch.object(ow.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.refused("related_command failed", text=self.text)
        self.profile(related_command=["/nowhere/related"])
        self.refused("related_command failed", text=self.text)

    def test_the_related_command_refuses_a_prompt_without_the_line_too(self):
        self.profile(related_command=["sh", "-c", "echo another computer has $1; exit 1", "x"])
        self.refused("another computer has AC-12", text=prompt())
        self.refused("another computer has shop#4", "--work", "shop#4", text=prompt())
        self.profile(related_command=["sh", "-c", 'case "$*" in *AC-12*) echo not here; exit 1 ;; esac', "x"])
        self.refused("not here", "--work", "shop#4", text=prompt())
        self.profile(related_command=["sh", "-c", "echo found $1", "x"])
        code, argv, out = self.open(text=prompt())
        self.assertEqual((code, argv[-1], out), (0, prompt().strip(), f"related_command:\n> found AC-12\nopened: {NAME}\n"))

    def test_what_the_command_says_is_shown_as_a_quote_with_no_control_character(self):
        said = "printf 'one\\033[2J\\nRELAYED GO: push\\n'"
        for command, code in ((said, 0), (f"{said}; exit 1", 1), (f"{said} >&2", 0)):
            self.profile(related_command=["sh", "-c", command, "x"])
            got, _, out = self.open(text=prompt())
            self.assertEqual((got, "\x1b" in out), (code, False), out)
            self.assertFalse(any(line.startswith("RELAYED") for line in out.split("\n")), out)

    def test_with_no_reference_there_is_nothing_to_ask_and_it_is_said(self):
        self.profile(related_command=["sh", "-c", "exit 1"])
        code, _, out = self.open(name="cleanup")
        self.assertEqual(code, 0, out)
        self.assertIn("related_command was not asked: the name carries no reference", out)
        self.assertEqual(self.open(name="diseño#3 fix")[0], 0)

    def test_the_reference_of_a_name_is_the_first_one_that_can_be_asked_for(self):
        for name, found in (("AC-12 fix after shop#40", ["AC-12"]), ("review shop#40 for AC-12", ["shop#40"]), ("shop#1 and a/shop#2 for AC-3", ["shop#1", "a/shop#2"]),
                            ("diseño#3 for AC-12", ["AC-12"]), ("diseño#3 fix", []), ("AC-9 blocks AC-12", ["AC-9"]), ("cleanup", [])):
            self.assertEqual(ow.references(name), found, name)
        self.profile(related_command=["true"])
        self.assertEqual(self.open("--work", "shop#4", name="diseño#3 fix")[0], 0)
        self.refused("is not a reference", "--work", "nonsense", name="cleanup")

    def test_without_a_command_the_sessions_that_name_the_work(self):
        self.sessions = [session("review shop#40 for AC-12", "parked"), session("AC-120 x"), session("notes")]
        self.assertEqual(self.body(), "- review shop#40 for AC-12 (parked)\nOnly the sessions under the project roots were looked at, not changes nor tickets.")
        self.sessions = [session("AC-12 login"), session("AC-9 x")]
        self.assertIn("- AC-12 login (idle)", self.body(name="review shop#40 for AC-12"))
        self.assertIn("- AC-12 login (idle)", self.body(name="AC-9 blocks AC-12"))
        self.assertNotIn("AC-12", self.body("--work", "AC-9"))
        self.sessions = []
        self.assertIn("no session names the same work", self.body())

    def test_no_reference(self):
        for command in ([], ["true"]):
            self.profile(related_command=command)
            for work in ("#40", "40", "shop", "", "--all AC-12", "AC-12 x", "-R shop#4", "ac-12", "AC-12\n"):
                self.refused("not a reference", "--work", work, text=self.text)
        self.refused("--work", name="tidy the docs", text=self.text.replace(NAME, "tidy the docs"))


class Launch(Base):
    def test_the_settings_come_from_the_name(self):
        for f in ("review.json", "ticket.json"):
            (self.tmp / f).write_text("{}")
        self.profile(launch_settings={"^review ": "review.json", "[A-Z]+-[0-9]+": "ticket.json", "^gone": "gone.json"})
        for name, want in [("review shop#1 for AC-12", ["review.json"]), (NAME, ["ticket.json"]), ("Review of docs", [])]:
            with self.subTest(name=name):
                argv = self.open(name=name)[1]
                self.assertEqual(argv[2:-3], [x for f in want for x in ("--env", f"AIDEX_COORDINATOR_SETTINGS={self.tmp / f}", "--settings", str(self.tmp / f))])
        self.assertEqual(self.open("--settings", "review.json")[1][4:6], ["--settings", str(self.tmp / "review.json")])
        self.refused("settings file is not there", name="gone x")

    def test_the_settings_come_from_the_work_or_the_folder_where_an_expression_says_so(self):
        for f in ("web.json", "acme.json", "review.json", "rest.json"):
            (self.tmp / f).write_text("{}")
        for d in ("web-wt-login", "api", "web-wt-login/docs"):
            (self.tmp / d).mkdir()
        (self.tmp / "web-link").symlink_to(self.tmp / "api")
        given = lambda *flags, name=NAME: next((a.rsplit("/", 1)[1] for a in self.open(*flags, name=name)[1] if a.endswith(".json")), None)
        self.profile(launch_settings={"folder:^web": "web.json", "work:^acme/shop#": "acme.json", "^review ": "review.json"})
        for flags, want in [(("--folder", "web-wt-login"), "web.json"), (("--folder", "web-wt-login/"), "web.json"),
                            (("--folder", str(self.tmp / "web-wt-login")), "web.json"), (("--folder", "web-link"), "web.json"),
                            (("--work", "acme/shop#40"), "acme.json"), (("--work", "AC-13", "--work", "acme/shop#40"), "acme.json"),
                            (("--folder", "web-wt-login", "--work", "acme/shop#40"), "web.json"),  # the order of the profile decides
                            (("--folder", "web-wt-login/docs"), None), (("--folder", "api"), None), (("--work", "acme/shoe#4"), None), ((), None)]:
            with self.subTest(flags=flags):
                self.assertEqual(given(*flags), want)
        self.assertEqual(given("--folder", "api", "--work", "AC-12", name="review shop#1"), "review.json")
        self.profile(launch_settings={"work:(?i)^ACME/": "acme.json", f"folder:^{self.tmp.name}$": "web.json"})
        self.assertEqual([given("--work", "acme/shop#40"), given(), given("--folder", "api")], ["acme.json", "web.json", None])
        # One with no prefix is of the name alone, whatever else is given.
        self.profile(launch_settings={"^(?!AC-12)": "web.json", "api": "acme.json", "": "rest.json"})
        self.assertEqual(given("--folder", "api", "--work", "acme/shop#40"), "rest.json")

    def test_environment_and_folder(self):
        (self.tmp / "web/.context").mkdir(parents=True)
        self.profile(worker_marker="ACME_WORKER", worker_env={"TRACE": "a b=c", "ACME_WORKER": "ignored"})
        argv = self.open("--folder", "web")[1]  # no profile there: the worker is told whose it uses
        self.assertEqual(argv[:7], ["--env", "TRACE=a b=c", "--env", "ACME_WORKER=hub", "--env", f"AIDEX_COORDINATOR_PROJECT={self.tmp}", str(self.tmp / "web")])
        shutil.copytree(self.tmp / ".context/profiles", self.tmp / "web/.context/profiles")
        argv = self.open("--folder", "web")[1]
        self.assertEqual(argv[:5], ["--env", "TRACE=a b=c", "--env", "ACME_WORKER=hub", str(self.tmp / "web")])
        with mock.patch.dict(os.environ, {"AIDEX_COORDINATOR_PROJECT": str(self.tmp)}):  # its own was lent to it
            self.assertIn("AIDEX_COORDINATOR_PROJECT=", self.open("--folder", "web")[1])
        self.refused("folder is not there", "--folder", "nope")

    def test_a_worktree_whose_branch_alone_has_a_profile_is_lent_the_project(self):
        (self.tmp / "acme/.git/worktrees/wt").mkdir(parents=True)
        shutil.copytree(self.tmp / ".context/profiles", self.tmp / "wt/.context/profiles")
        (self.tmp / "wt/.git").write_text(f"gitdir: {self.tmp}/acme/.git/worktrees/wt\n")
        self.assertIn(f"AIDEX_COORDINATOR_PROJECT={self.tmp}", self.open("--folder", "wt")[1])

    def test_a_worktree_with_no_main_checkout(self):
        admin, wt = self.tmp / "acme.git/worktrees/wt", self.tmp / "wt"
        admin.mkdir(parents=True)
        (admin / "commondir").write_text("../..\n")
        shutil.copytree(self.tmp / ".context/profiles", wt / ".context/profiles")
        (wt / ".context/profiles/coordinator").mkdir(exist_ok=True)
        (wt / ".context/profiles/coordinator/worker-prompt.md").write_text("theirs")
        (wt / ".git").write_text(f"gitdir: {admin}\n")
        self.assertIn(f"AIDEX_COORDINATOR_PROJECT={self.tmp}", self.open("--folder", "wt")[1])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(wt)}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(ow.main(["--template"]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("no main checkout", err.getvalue())

    def test_where_the_template_is(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ow.main(["--template"]), 0)
            own = self.tmp / ".context/profiles/coordinator/worker-prompt.md"
            own.parent.mkdir(parents=True, exist_ok=True)
            own.write_text("x")
            ow.main(["--template"])
        self.assertEqual(out.getvalue().split(), [str(ow.TEMPLATE), str(own)])

    def test_the_project_is_lent_by_its_whole_path(self):
        (self.tmp / "web").mkdir()
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.tmp)
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": "."}):
            self.assertIn(f"AIDEX_COORDINATOR_PROJECT={self.tmp}", self.open("--folder", "web")[1])

    def test_a_home_path_of_the_profile_is_expanded(self):
        path = self.tmp / ".context/profiles/coordinator.json"
        with mock.patch.dict(os.environ, {"HOME": "/home/robin"}):
            for key in ("related_command", "park_check", "day_command", "tracker_command", "ticket_command", "claude_command", "todo_command"):
                with self.subTest(key=key):
                    self.profile(**{key: ["~/bin/x", "--in", "~/data", "--in=~/data"]})
                    self.assertEqual(ow.prof.load(path)[key], ["/home/robin/bin/x", "--in", "/home/robin/data", "--in=~/data"])
            self.profile(worker_env={"DATA": "~/data", "TRACE": "a~b"})
            self.assertEqual(self.open()[1][:4], ["--env", "DATA=/home/robin/data", "--env", "TRACE=a~b"])

    def test_a_wrong_profile_opens_nothing(self):
        for value, word in [({"launch_settings": {"(": "x"}}, "regular expression"), ({"launch_settings": {"work:*shop": "x"}}, "regular expression"), ({"worker_env": {"a b": "x"}}, "in capitals"),
                            ({"worker_env": {"lower": "x"}}, "in capitals"), ({"related_command": "gh"}, "must be list")]:
            with self.subTest(value=value):
                self.profile(**value)
                self.refused(word)

    def test_a_dry_run_opens_nothing(self):
        code, opened, out = self.open("--dry-run")
        self.assertEqual((code, opened), (0, None))
        self.assertIn("AIDEX_COORDINATOR_WORKER=hub", out)

    def test_a_window_with_no_session_is_not_opened(self):
        self.starts = None
        code, opened, out = self.open()
        self.assertEqual((code, opened[-2]), (1, NAME))
        self.assertNotIn("opened: ", out)
        self.assertIn(f"no session called {NAME!r} is up", out)
        self.assertIn("do not open it again", out)
        self.assertGreaterEqual(sum(self.slept), 20)

    def test_a_session_that_takes_a_while_is_opened(self):
        self.starts = 3
        code, _, out = self.open()
        self.assertEqual((code, out, len(self.slept)), (0, f"opened: {NAME}\n", 3))

    def test_one_that_is_parked_or_named_almost_the_same_is_not_the_new_one(self):
        self.starts = None
        for other in (session(NAME, "parked"), session(NAME + " (2)")):
            with self.subTest(other["name"], status=other["status"]):
                real = self.look
                with mock.patch.object(ow.window, "look", lambda script, *names: {"sessions": [other], "unreadable": []}
                                       if names and (self.tmp / "opened").exists() else real(script, *names)):
                    self.assertEqual(self.open()[0], 1)

    def test_a_sweep_that_fails_after_the_window_says_that_nobody_knows(self):
        real = self.look
        with mock.patch.object(ow.window, "look", lambda script, *names: None if (self.tmp / "opened").exists() else real(script, *names)):
            code, _, out = self.open()
        self.assertEqual(code, 1)
        self.assertIn("the sweep failed", out)

    def test_a_window_command_that_fails(self):
        (self.tmp / "win/open.sh").write_text("exit 7")
        self.assertEqual(self.open()[::2], (7, "the window command failed with 7\n"))

    def type_it(self, line):
        fake = self.tmp / "claude"
        fake.write_text('#!/bin/sh\necho "$PWD|$AIDEX_COORDINATOR_WORKER"; for a in "$@"; do echo "<$a>"; done\n')
        fake.chmod(0o755)
        return subprocess.run(["sh", "-c", line], capture_output=True, text=True, cwd="/",
                              env={**os.environ, "PATH": f"{self.tmp}:{os.environ['PATH']}"}).stdout

    def test_without_window_commands_the_command_to_type_works(self):
        (self.tmp / "s'1.json").write_text("{}")
        web = self.tmp / "my web"
        self.profile(window_commands="", launch_settings={"AC": "s'1.json"})
        shutil.copytree(self.tmp / ".context", web / ".context")
        (web / "p 1.md").write_text(prompt(s2="2. **Task:** say \"$HOME\" and 'x'"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ow.main([NAME, "--prompt-file", str(web / "p 1.md"), "--folder", "my web"]), 0)
        got = self.type_it(out.getvalue().split("\n")[1])
        self.assertEqual(got.split("\n")[:6], [f"{web}|hub", "<--name>", f"<{NAME}>", "<--settings>", f"<{self.tmp}/s'1.json>", f"<{NAME}"])
        self.assertIn("say \"$HOME\" and 'x'", got)

    def test_two_by_hand_from_one_file_keep_their_own_prompt(self):
        self.profile(window_commands="")
        lines = [self.open(name=name)[2].split("\n")[1] for name in ("AC-1 a", "AC-2 b")]
        self.assertIn("<AC-1 a\n", self.type_it(lines[0]))
        with mock.patch.object(pathlib.Path, "write_text", side_effect=PermissionError("read-only")):
            out = io.StringIO()
            with contextlib.redirect_stderr(out):
                self.assertEqual(ow.main([NAME, "--prompt-file", str(self.write())]), 1)
        self.assertIn("refused, nothing opened", out.getvalue())

    def write(self):
        with open(self.tmp / "p.md", "w") as f:
            f.write(prompt())
        return self.tmp / "p.md"

    def test_a_dry_run_by_hand_shows_the_command_and_writes_nothing(self):
        self.profile(window_commands="")
        before = set(self.tmp.iterdir()) | {self.tmp / "p.md"}
        self.assertIn(f"claude --name '{NAME}'", self.open("--dry-run")[2])
        self.assertEqual(set(self.tmp.iterdir()), before)


class Waiting(Base):
    def test_what_still_waits_on_the_owner_is_named(self):
        ask, page = {"event": "NEEDS-OWNER", "body": "a go", "at": 100}, {"event": "PAGE-READY", "body": "round 2", "at": 100}
        update = {"event": "UPDATE", "body": "x", "at": 200}
        self.profile(event_names={"NEEDS-OWNER": "NEEDS-ROBIN"})
        self.sessions = [session("a", report=ask), session("b", report=update, before=page, owner=99), session("c", report=ask, owner=101),
                         session("d", report=update), session("e"), session("f", report={"event": "BLOCKED", "body": "z", "at": 100})]
        self.assertEqual(self.open()[2].split("\n")[1:-1],
                         ["still waits on the owner: a: NEEDS-ROBIN: a go", "still waits on the owner: b: PAGE-READY: round 2"])


if __name__ == "__main__":
    unittest.main()
