#!/usr/bin/env python3
"""hooks/coordinator_profile.py: the file of this computer, read over the profile that a repository shares."""
import json
import os
import pathlib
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
sys.path.insert(0, str(ROOT / "hooks"))
import coordinator_profile as prof  # noqa: E402

SHARED = ".context/profiles/coordinator.json"
LOCAL = ".context/profiles/coordinator.local.json"


class Local(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.main = self.tmp / "acme"
        self.write(self.main, SHARED, tiler_space="home", worker_env={"A": "1", "B": "2"}, ports=["8000"], day_command=["day"])

    def write(self, project, name, **value):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(json.dumps(value))

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        who = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null"]
        subprocess.run(["git", *who, *args], cwd=self.main, env=env, check=True, capture_output=True)

    def load(self, project=None):
        return prof.load((project or self.main) / SHARED)

    def test_each_field_of_it_replaces_the_whole_field(self):
        self.write(self.main, LOCAL, tiler_space="", worker_env={"A": "3"}, ports=[], day_command=[])
        p = self.load()
        self.assertEqual((p["tiler_space"], p["worker_env"], p["ports"], p["day_command"]), ("", {"A": "3"}, [], []))

    def test_a_field_that_it_does_not_name_stays(self):
        shared = {**prof.DEFAULTS, "tiler_space": "home", "worker_env": {"A": "1", "B": "2"}, "ports": ["8000"], "day_command": ["day"]}
        self.assertEqual(self.load(), shared)
        self.write(self.main, LOCAL, tiler_space="work")
        self.assertEqual(self.load(), {**shared, "tiler_space": "work"})

    def test_a_wrong_one_is_an_error_that_names_it(self):
        for value in ({"nope": ""}, {"tiler_space": 3}, {"coordinator": " "}, {"claude_command": []}, {"parked_folder": "parked"}):
            with self.subTest(value=value):
                self.write(self.main, LOCAL, **value)
                self.assertRaisesRegex(prof.ProfileError, r"coordinator\.local\.json", self.load)
        (self.main / LOCAL).write_text("")
        self.assertRaisesRegex(prof.ProfileError, r"coordinator\.local\.json", self.load)
        (self.main / LOCAL).unlink()
        (self.main / LOCAL).symlink_to(self.tmp / "nowhere")
        self.assertRaisesRegex(prof.ProfileError, r"coordinator\.local\.json", self.load)

    def test_pane_sessions_is_one_of_two_words(self):
        self.assertEqual(self.load()["pane_sessions"], "totals")
        self.write(self.main, LOCAL, pane_sessions="rows")
        self.assertEqual(self.load()["pane_sessions"], "rows")
        for value in ("", "Rows", True):
            self.write(self.main, LOCAL, pane_sessions=value)
            self.assertRaisesRegex(prof.ProfileError, "pane_sessions", self.load)

    def test_the_terminals_that_are_left_out_have_the_names_the_sweep_gives(self):
        self.assertEqual(self.load()["leave_out_terminals"], [])
        self.write(self.main, LOCAL, leave_out_terminals=["zed", "code"])
        self.assertEqual(self.load()["leave_out_terminals"], ["zed", "code"])
        for value in (["Zed"], ["none"], [""], "zed"):
            self.write(self.main, LOCAL, leave_out_terminals=value)
            self.assertRaisesRegex(prof.ProfileError, "leave_out_terminals", self.load)

    def test_status_command_is_a_command(self):
        self.assertEqual(self.load()["status_command"], [])
        self.write(self.main, LOCAL, status_command=["~/status", "--all"])
        self.assertEqual(self.load()["status_command"], [os.path.expanduser("~/status"), "--all"])
        for value in ("status", [1], {}):
            self.write(self.main, LOCAL, status_command=value)
            self.assertRaisesRegex(prof.ProfileError, "status_command", self.load)

    def test_a_worktree_reads_that_of_its_main_checkout(self):
        self.write(self.main, "apps/web/" + SHARED, tiler_space="home")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.write(self.main, LOCAL, tiler_space="work")
        self.write(self.main, "apps/web/" + LOCAL, tiler_space="web")
        for option in ("false", "true"):
            wt = self.tmp / f"wt-{option}"
            self.git("-c", f"worktree.useRelativePaths={option}", "worktree", "add", "-q", "--detach", str(wt))
            self.assertEqual(self.load(wt)["tiler_space"], "work")
            self.assertEqual((wt / ".git").read_text().startswith("gitdir: .."), option == "true")
            self.assertEqual(self.load(wt / "apps/web")["tiler_space"], "web")  # a project in a folder of the repository
            (self.tmp / "deep/er").mkdir(parents=True, exist_ok=True)
            for project, space in ((wt, "work"), (wt / "apps/web", "web")):
                link = self.tmp / f"deep/er/{option}-{space}"
                link.symlink_to(project)
                self.assertEqual(self.load(link)["tiler_space"], space)
            self.write(wt, LOCAL, tiler_space="mine")  # one file for the computer, not one for each worktree
            self.assertEqual(self.load(wt)["tiler_space"], "work")

    def test_the_project_of_a_session_in_a_folder_without_a_profile(self):
        bare, own = self.tmp / "bare", self.tmp / "own"
        bare.mkdir()
        self.write(own, SHARED)
        given = {"AIDEX_COORDINATOR_PROJECT": str(self.main)}
        for folder, env, want in [(bare, given, self.main), (own, given, self.main), (own, {}, own), (bare, {}, bare), (bare, {"AIDEX_COORDINATOR_PROJECT": ""}, bare)]:
            for by in ("variable", "cwd"):
                with self.subTest(folder=folder.name, env=env, by=by), mock.patch.dict(os.environ, env):
                    for key in {"CLAUDE_PROJECT_DIR", "AIDEX_COORDINATOR_PROJECT"} - set(env):
                        os.environ.pop(key, None)
                    if by == "variable":
                        os.environ["CLAUDE_PROJECT_DIR"] = str(folder)
                    self.assertEqual(prof.path_of({"cwd": str(folder)}), want / SHARED)

    def test_the_commands_of_a_worktree_are_never_those_of_its_branch(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.write(self.main, "apps/web/README", a="b")
        wt = self.tmp / "wt"
        self.git("worktree", "add", "-q", "--detach", str(wt))
        self.write(wt, SHARED, claude_command=["theirs"], digest=["theirs"])
        self.write(wt, "apps/web/" + SHARED, claude_command=["theirs"])  # one that only the branch has
        with mock.patch.dict(os.environ):
            for key in ("CLAUDE_PROJECT_DIR", "AIDEX_COORDINATOR_PROJECT"):
                os.environ.pop(key, None)
            path = prof.path_of({"cwd": str(wt)})
            self.assertEqual(path, self.main / SHARED)
            self.assertEqual((prof.load(path)["claude_command"], prof.load(path)["digest"]), (["claude"], []))
            self.assertFalse(prof.exists(prof.path_of({"cwd": str(wt / "apps/web")})))

    def test_a_worktree_with_no_main_checkout_has_no_profile(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.git("clone", "-q", "--bare", ".", str(self.tmp / "acme.git"))
        self.git("init", "-q", str(self.tmp / "super"))
        self.git("-C", str(self.tmp / "super"), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.main), "sub")
        for repo in ("acme.git", "super/sub"):
            wt = self.tmp / f"wt-{repo[:5]}"
            self.git("-C", str(self.tmp / repo), "worktree", "add", "-q", "--detach", str(wt))
            self.write(wt, SHARED, digest=["theirs"])
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(wt), "AIDEX_COORDINATOR_PROJECT": ""}):
                with self.assertRaisesRegex(prof.ProfileError, "no main checkout"):
                    prof.load(prof.path_of({}))
                os.environ["AIDEX_COORDINATOR_PROJECT"] = str(self.main)
                self.assertEqual(prof.load(prof.path_of({}))["digest"], [])
        self.assertEqual(self.load(self.tmp / "super/sub")["tiler_space"], "home")
        shutil.rmtree(self.tmp / "acme.git")
        self.assertRaisesRegex(prof.ProfileError, "no main checkout", self.load, self.tmp / "wt-acme.")
        named = self.tmp / "super/.git/modules/worktrees/x"  # a submodule may be called that
        named.mkdir(parents=True)
        (self.main / ".git").rename(self.tmp / "git-of-main")
        (self.main / ".git").write_text(f"gitdir: {named}\n")
        self.assertEqual(self.load()["tiler_space"], "home")

    def test_a_submodule_inside_a_worktree_has_no_profile(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        top, wt = self.tmp / "super", self.tmp / "wt"
        self.git("init", "-q", str(top))
        allow = ("-c", "protocol.file.allow=always")
        self.git("-C", str(top), *allow, "submodule", "add", "-q", str(self.main), "sub")
        self.git("-C", str(top), "commit", "-qm", "x")
        self.git("-C", str(top), "worktree", "add", "-q", "--detach", str(wt))
        self.git("-C", str(wt), *allow, "submodule", "update", "-q", "--init")
        self.assertIn("/worktrees/wt/modules/sub", (wt / "sub/.git").read_text() + os.path.realpath(wt / "sub" / (wt / "sub/.git").read_text()[8:].strip()))
        self.write(wt / "sub", SHARED, digest=["theirs"])
        self.assertRaisesRegex(prof.ProfileError, "no main checkout", self.load, wt / "sub")
        self.assertEqual(self.load(top / "sub")["tiler_space"], "home")
        shutil.rmtree(top)
        self.assertRaisesRegex(prof.ProfileError, "no main checkout", self.load, wt / "sub")

    def test_the_launch_command_names_its_files_whole(self):
        (self.main / "tools").mkdir()
        (self.main / "tools/claude.py").write_text("")
        (self.main / "run.py").write_text("")
        for command, fits in ((["env", "A=/x", "claude"], 1), (["npx", "@acme/claude"], 1), (["python3", "run.py"], 0), (["python3", "tools"], 0), (["claude"], 1), (["/x/claude"], 1), (["~/claude"], 1), (["env", "--x=a/b", "claude"], 1),
                              (["python3", "tools/claude.py"], 0), (["./claude"], 0), (["../claude"], 0), ([], 0)):
            self.write(self.main, SHARED, claude_command=command)
            with self.subTest(command=command):
                if fits:
                    self.load()
                else:
                    self.assertRaisesRegex(prof.ProfileError, "claude_command", self.load)

    def test_a_submodule_or_an_unknown_git_file_reads_its_own(self):
        self.write(self.main, LOCAL, tiler_space="work")
        for text in (f"gitdir: {self.tmp}/super/.git/modules/acme\n", "nonsense\n", ""):
            (self.main / ".git").write_text(text)
            self.assertEqual(self.load()["tiler_space"], "work", text)

    def test_a_git_file_with_strange_bytes(self):
        (self.main / ".git").write_bytes(b"gitdir: /caf\xe9/.git/worktrees/x\n")
        self.assertEqual(self.load()["tiler_space"], "home")
        (self.main / ".git").write_bytes(b"gitdir: /a\0b/.git/worktrees/x\n")
        self.assertRaises(prof.ProfileError, self.load)


if __name__ == "__main__":
    unittest.main()
