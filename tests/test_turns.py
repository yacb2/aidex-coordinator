#!/usr/bin/env python3
"""scripts/turns.py with lsof, ps, docker, xcrun and `claude agents --json` faked, against a throwaway profile."""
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
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("turns", ROOT / "scripts/turns.py")
turns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(turns)

W = "/nowhere/acme"
SHARED = W + "/api"
CFG = {"ports": {3000, 3001}, "roots": [W], "shared": SHARED}
LSOF_HEAD = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
LABEL = "com.docker.compose.project.working_dir="
SIM = {"rt": [{"name": "Phone", "udid": "U-1", "state": "Booted"}]}


class Fake:
    def __init__(self, listeners=(), procs=None, cwds=None, agents=(), docker=None, sims=None, down=()):
        self.listeners, self.procs, self.cwds = listeners, procs or {}, cwds or {}
        self.agents, self.docker, self.sims, self.down = list(agents), docker, sims, down

    def __call__(self, argv):
        if argv[0] in self.down or argv[0] == "claude" and "claude" in self.down:
            return False, ""
        if argv[0] == "lsof" and "-a" in argv:
            pid = int(argv[argv.index("-p") + 1])
            return True, f"p{pid}\nfcwd\nn{self.cwds[pid]}\n" if pid in self.cwds else ""
        if argv[0] == "lsof":
            return True, LSOF_HEAD + "".join(f"{c} {pid} u 20u IPv6 0x1 0t0 TCP *:{port} (LISTEN)\n"
                                             for c, pid, port in self.listeners)
        if argv[0] == "ps":
            field, pid = argv[2].rstrip("="), int(argv[4])
            p = self.procs.get(pid)
            return True, (p[{"ppid": 0, "comm": 1, "command": 2, "lstart": 3}[field]] + "\n" if p else "")
        if argv[:3] == ["claude", "agents", "--json"]:
            return True, json.dumps(self.agents)
        if argv[0] == "docker":
            return (False, "") if self.docker is None else (True, "\n".join(json.dumps(c) for c in self.docker))
        if argv[0] == "xcrun":
            return (False, "") if self.sims is None else (True, json.dumps({"devices": self.sims}))
        raise AssertionError(argv)


def proc(ppid, comm, command=None, start="Tue Nov 24 14:04:00 2026"):
    return (str(ppid), comm, command or comm, start)


def session(name, pid=9):
    return {"pid": pid, "name": name, "cwd": W, "status": "idle"}


def orphan_server(cwd, port=3001, **kw):
    return Fake(listeners=[("node", 500, port)], procs={500: proc(1, "node")}, cwds={500: cwd}, **kw)


def containers(folder, *names):
    return [{"Names": n, "Labels": "a=b," + LABEL + folder + ",c=d"} for n in names or ("web-1",)]


def collect(fake, **cfg):
    return turns.collect(fake, {**CFG, **cfg})


def first(fake, **cfg):
    r = collect(fake, **cfg)[0][0]
    return r["holder"], r["orphan"]


class Holder(unittest.TestCase):
    def test_listener_held_through_parent_chain(self):
        f = Fake(listeners=[("node", 500, 3001)], cwds={500: W + "/web"},
                 procs={500: proc(400, "node"), 400: proc(300, "/bin/zsh"), 300: proc(1, "/usr/local/bin/claude")},
                 agents=[session("AC-12 form", 300)])
        rows, missing = collect(f)
        self.assertEqual([(r["resource"], r["pid"], r["holder"], r["orphan"]) for r in rows],
                         [(":3001", 500, "AC-12 form", False)])
        self.assertEqual(missing, ["docker", "simctl"])

    def test_folder_and_name_match_by_id(self):
        for folder, name, matched in [
            ("_wt/web-wt-ac-12-invoice-export/web", "AC-12 invoice export", True),
            ("_wt/web-wt-AC-12-x", "ac-12 notes (2)", True),
            ("_wt/web-wt-review-shop-front-40/x", "Review shop-front#40", True),
            ("_wt/web-wt-review-shop-front-40/x", "review shop-front#400", False),
            ("_wt/web-wt-ac-31-x", "AC-3157 a", False),
            ("_wt/web-wt-ac-3157-x", "AC-31 a", False),
            ("_wt/web-wt-ac-12-x", "AC12 a", False),
            ("_wt/web-wt-ac-12-x", "BD-12 a", False),
            ("web", "form (12)", False),
            ("_wt/web-wt-dark-mode", "dark mode", False),
        ]:
            with self.subTest(folder=folder, name=name):
                who, orphan = first(orphan_server(f"{W}/{folder}", agents=[session(name)]))
                self.assertEqual(orphan, not matched)
                if matched:
                    self.assertEqual(who, f"{name} (by folder)")

    def test_the_name_of_a_root_is_not_an_id(self):
        root = "/nowhere/team-7"
        self.assertTrue(first(orphan_server(root + "/web", agents=[session("team-7 cleanup")]), roots=[root])[1])

    def test_orphan_texts(self):
        self.assertEqual(first(orphan_server(W + "/web"))[0],
                         "ORPHAN (parent chain dead to launchd; no session matches the folder)")
        self.assertEqual(first(orphan_server(W + "/_wt/web-wt-ac-12-x"))[0],
                         "ORPHAN (parent chain dead to launchd; no live session names ac-12; "
                         "check your turn grants before proposing a stop)")

    def test_null_or_empty_session_name_is_not_matched(self):
        f = orphan_server(W + "/_wt/web-wt-ac-12-x", agents=[session(None, 9), session("", 8)])
        self.assertTrue(first(f)[1])

    def test_two_folders_for_one_id_is_said(self):
        tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, tmp)
        for name in ("web-wt-ac-12-one", "web-wt-ac-12-two", "web-wt-ac-120"):
            (tmp / "_wt" / name / "web").mkdir(parents=True)
        (tmp / "_wt/notes-ac-12.txt").touch()
        f = orphan_server(str(tmp / "_wt/web-wt-ac-12-one/web"), agents=[session("AC-12 form (6)")])
        self.assertEqual(first(f, roots=[str(tmp)]), ("AC-12 form (6) (by folder, ambiguous: 2 folders for ac-12)", False))
        single = orphan_server(str(tmp / "_wt/web-wt-ac-120/web"), agents=[session("AC-120 x")])
        self.assertEqual(first(single, roots=[str(tmp)]), ("AC-120 x (by folder)", False))

    def test_claude_ancestor_unknown_to_agents_is_alive(self):
        f = Fake(listeners=[("node", 500, 3000)], procs={500: proc(300, "node"), 300: proc(1, "claude")}, cwds={500: W + "/x"})
        self.assertEqual(first(f), ("unlisted claude pid 300 (alive)", False))

    def test_unnamed_session_on_chain(self):
        f = Fake(listeners=[("node", 500, 3000)], procs={500: proc(300, "node"), 300: proc(1, "claude")}, cwds={500: W + "/x"},
                 agents=[session(None, 300)])
        self.assertEqual(first(f), ("unnamed session pid 300", False))

    def test_agents_unavailable_is_unknown_not_orphan(self):
        rows, missing = collect(orphan_server(W + "/web", down=("claude",)))
        self.assertEqual((rows[0]["orphan"], rows[0]["holder"]), (False, "unknown (claude agents unavailable)"))
        self.assertEqual(missing[0], "claude agents")


class Shared(unittest.TestCase):
    def test_shared_whoever_runs_it(self):
        for label, fake in [
            ("container, nobody", Fake(docker=containers(SHARED))),
            ("listener, nobody", orphan_server(SHARED + "/src", 8000)),
            ("listener, started by a session", Fake(listeners=[("py", 500, 8000)], cwds={500: SHARED}, agents=[session("AC-1", 300)],
                                                    procs={500: proc(300, "py"), 300: proc(1, "claude")})),
            ("container, a session names its folder", Fake(docker=containers(SHARED), agents=[session("AC-1")])),
        ]:
            with self.subTest(label):
                self.assertEqual(first(fake), ("shared stack (never stop)", False))

    def test_shared_outside_the_roots_is_still_listed(self):
        self.assertEqual(first(Fake(docker=containers("/nowhere/infra")), shared="/nowhere/infra")[0], turns.SHARED)

    def test_a_neighbour_folder_is_not_shared(self):
        self.assertTrue(first(Fake(docker=containers(SHARED + "-old")))[1])

    def test_no_shared_stack(self):
        self.assertTrue(first(Fake(docker=containers(SHARED)), shared="")[1])


class Listed(unittest.TestCase):
    def test_which_listeners_count(self):
        f = Fake(listeners=[("a", 1, 7000), ("b", 2, 5555), ("c", 3, 3000), ("d", 4, 5556), ("e", 5, 5557)],
                 procs={n: proc(1, "x") for n in range(1, 6)},
                 cwds={1: "/Applications/x", 2: W + "/tool", 3: "/Applications/x", 4: W, 5: W + "-other"})
        self.assertEqual([r["resource"] for r in collect(f)[0]], [":3000", ":5555", ":5556"])

    def test_session_own_listener_is_skipped(self):
        f = Fake(listeners=[("claude", 300, 50000), ("node", 500, 3000), ("2.1", 4242, 55000)],
                 procs={300: proc(1, "claude"), 500: proc(300, "node"), 4242: proc(1, "/nowhere/bin/claude")},
                 cwds={300: W, 500: W + "/x", 4242: W}, agents=[session("s", 300)])
        self.assertEqual([r["resource"] for r in collect(f)[0]], [":3000"])

    def test_containers(self):
        outside = containers("/nowhere/other", "other")
        inside = containers(W + "/_wt/web-wt-review-api-17/api", "shop-store-1", "shop-front-1")
        f = Fake(docker=outside + inside + [{"Names": "loose", "Labels": ""}], agents=[session("review api#17")])
        rows, missing = collect(f)
        self.assertEqual({r["resource"]: r["holder"] for r in rows},
                         {"docker shop-store-1, shop-front-1": "review api#17 (by folder)", "docker loose": "n/a (no compose label)"})
        self.assertNotIn("docker", missing)

    def test_orphans_first_and_simulator_shows_metro_holder(self):
        f = Fake(listeners=[("node", 500, 3000), ("node", 700, 8081)],
                 procs={500: proc(300, "node"), 300: proc(1, "claude"), 700: proc(1, "node")},
                 cwds={500: W + "/x", 700: W + "/web"}, agents=[session("AC-1 mobile", 300)], sims=SIM)
        rows = collect(f)[0]
        self.assertEqual([r["orphan"] for r in rows], [True, False, False])
        self.assertEqual(rows[0]["resource"], ":8081")
        self.assertEqual(rows[2]["holder"], "Metro :8081 ORPHAN pid 700")
        self.assertIn("U-1", rows[2]["resource"])

    def test_metro_outside_the_roots_counts_only_with_a_simulator(self):
        rows = collect(orphan_server("/nowhere/other", 8081, sims=SIM))[0]
        self.assertEqual([r["resource"] for r in rows], [":8081", "simulator Phone U-1"])
        self.assertEqual(collect(orphan_server("/nowhere/other", 8081, sims={}))[0], [])

    def test_simulator_with_no_metro(self):
        self.assertEqual(first(Fake(sims=SIM))[0], "no Metro holder")
        self.assertEqual(first(Fake(sims=SIM, down=("lsof",)))[0], "unknown (lsof unavailable)")


class Main(unittest.TestCase):
    def setUp(self):
        self.project = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.project)
        env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.project), "HOME": str(self.project / "home")})
        env.start()
        self.addCleanup(env.stop)

    def profile(self, value):
        folder = self.project / ".context/profiles"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "coordinator.json").write_text(value if isinstance(value, str) else json.dumps(value))

    def out(self, fake, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(turns.main(list(args), run=fake), 0)
        return out.getvalue().splitlines()

    def holders(self, fake):
        return {r["resource"]: r["holder"] for r in json.loads("\n".join(self.out(fake, "--json")))["rows"]}

    def test_nothing_to_look_at_is_one_line_and_nothing_is_read(self):
        def never(argv):
            raise AssertionError(argv)

        for profile, word in [(None, "no profile"), ({}, "no 'ports'"), ({"shared_stack": "api"}, "no 'ports'"),
                              ({"ports": [], "project_roots": [""]}, "no 'ports'"), ("{", "Expecting")]:
            with self.subTest(profile=profile):
                if profile is not None:
                    self.profile(profile)
                lines = self.out(never)
                self.assertEqual(len(lines), 1, lines)
                self.assertIn(word, lines[0])

    def test_invalid_port_is_refused(self):
        for port in ["0", "65536", "100000", "", "web", "30 00", "3000\n", "-1", "03000"]:
            with self.subTest(port=port):
                self.profile({"ports": [port]})
                self.assertIn("'ports' takes port numbers", self.out(Fake())[0])
        for value, word in [([3000], "only strings"), ("3000", "must be list")]:
            with self.subTest(value=value):
                self.profile({"ports": value})
                self.assertIn(word, self.out(Fake())[0])

    def test_ports_at_the_bounds_are_shown(self):
        self.profile({"ports": ["1", "65535"]})
        f = Fake(listeners=[("a", 1, 1), ("b", 2, 65535), ("c", 3, 3000)], procs={n: proc(1, "x") for n in (1, 2, 3)})
        self.assertEqual(list(self.holders(f)), [":1", ":65535"])

    def test_roots_and_shared_stack_are_expanded(self):
        for root, shared, base in [("~/code", "~/code/api", "home/code"), ("code/", "code/api", "code")]:
            with self.subTest(root=root):
                self.profile({"project_roots": [root], "shared_stack": shared})
                base = str(self.project / base)
                f = Fake(docker=containers(base + "/api", "a") + containers(base + "/web", "w"))
                got = self.holders(f)
                self.assertEqual(got["docker a"], "shared stack (never stop)")
                self.assertTrue(got["docker w"].startswith("ORPHAN"))

    def test_a_root_behind_a_link_matches_the_real_path(self):
        (self.project / "real").mkdir()
        (self.project / "link").symlink_to("real")
        self.profile({"project_roots": ["link"]})
        self.assertEqual(list(self.holders(orphan_server(str(self.project / "real/web"), 9999))), [":9999"])

    def test_docker_missing_is_one_line_and_never_shown_as_free(self):
        self.profile({"ports": ["3000"]})
        self.assertEqual(self.out(Fake(sims={}))[-2:], ["nothing seen in what could be read", "unavailable: docker"])
        self.assertEqual(self.out(Fake(sims={}, docker=[]))[-1], "no shared resource in use")

    def test_json_names_what_could_not_be_read(self):
        self.profile({"ports": ["3000"]})
        self.assertEqual(json.loads("\n".join(self.out(Fake(), "--json")))["unavailable"], ["docker", "simctl"])

    def test_run_as_a_script_without_a_profile(self):
        r = subprocess.run([sys.executable, "-I", ROOT / "scripts/turns.py"], capture_output=True, text=True, cwd=self.project)
        self.assertEqual((r.returncode, r.stderr, len(r.stdout.splitlines())), (0, "", 1))


class Run(unittest.TestCase):
    def test_a_command_that_cannot_answer_is_not_ok(self):
        self.assertEqual(turns.run(["/nowhere/docker"]), (False, ""))
        self.assertFalse(turns.run(["sh", "-c", "echo daemon down >&2; exit 1"])[0])
        self.assertTrue(turns.run(["sh", "-c", "exit 1"])[0])


if __name__ == "__main__":
    unittest.main()
