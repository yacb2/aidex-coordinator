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
sys.path.insert(0, str(ROOT / "tests"))
import isolate  # noqa: E402,F401  before anything of the plugin is loaded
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
    """`down` says which commands fail: it takes the arguments, so one lsof can fail and another answer."""

    def __init__(self, listeners=(), procs=None, cwds=None, agents=(), docker=(), sims=None, down=lambda argv: False):
        self.listeners, self.procs, self.cwds = listeners, procs or {}, cwds or {}
        self.agents, self.docker, self.sims, self.down = list(agents), docker, sims, down

    def __call__(self, argv):
        if self.down(argv):
            return False, ""
        if argv[0] == "lsof" and "-a" in argv:
            pids = [int(p) for p in argv[argv.index("-p") + 1].split(",")]
            return True, "".join(f"p{p}\nfcwd\nn{self.cwds[p]}\n" for p in pids if p in self.cwds)
        if argv[0] == "lsof":
            return True, LSOF_HEAD + "".join(f"{c} {pid} u 20u IPv6 0x1 0t0 TCP *:{port} (LISTEN)\n"
                                             for c, pid, port in self.listeners)
        if argv == ["ps", "-axo", "pid=,ppid=,lstart=,comm="]:
            return True, "".join(f"{n:>5} {p[0]:>5} {p[3]}     {p[1]}\n" for n, p in self.procs.items())
        if argv == ["ps", "-axo", "pid=,command="]:
            return True, "".join(f"{n:>5} {p[2]}\n" for n, p in self.procs.items())
        if argv[:3] == ["claude", "agents", "--json"]:
            return True, json.dumps(self.agents)
        if argv[0] == "docker":
            return (False, "") if self.docker is None else (True, "\n".join(json.dumps(c) for c in self.docker))
        if argv[0] == "xcrun":
            return (False, "") if self.sims is None else (True, self.sims if isinstance(self.sims, str) else json.dumps({"devices": self.sims}))
        raise AssertionError(argv)


def proc(ppid, comm, command=None, start="Tue Nov 24 14:04:00 2026"):
    return (str(ppid), comm, command or comm, start)


def session(name, pid=9):
    return {"pid": pid, "name": name, "cwd": W, "status": "idle"}


def orphan_server(cwd, port=3001, **kw):
    return Fake(listeners=[("node", 500, port)], procs={500: proc(1, "node")}, cwds={500: cwd}, **kw)


def containers(folder, *names, ports=""):
    return [{"Names": n, "Labels": "a=b," + LABEL + folder + ",c=d", "Ports": ports} for n in names or ("web-1",)]


def published(docker, *ports, **kw):
    """One Docker process that listens for every container, as on a Mac."""
    return Fake(listeners=[("com.docke", 800, p) for p in ports], procs={800: proc(1, "/Applications/Docker.app/com.docker.backend")},
                cwds={800: "/nowhere/docker/data"}, docker=docker, **kw)


def down(*command):
    return lambda argv: argv[:len(command)] == list(command)


def one_lsof(argv):
    return argv[0] == "lsof" and "-a" in argv


def collect(fake, **cfg):
    return turns.collect(fake, {**CFG, **cfg})[:2]


def holders(fake, **cfg):
    return {r["resource"]: r["holder"] for r in collect(fake, **cfg)[0]}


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
        self.assertEqual(missing, ["simctl"])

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
            ("_wt/web-wt-ac-99-phase-2", "AC-12 phase-2", False),
            ("_wt/web-wt-ac-12-phase-2", "AC-12 phase-2", True),
            ("_wt/review-shop-front-40", "review other-front#40", False),
            ("_wt/review-api-v2-40", "review api-v2#40", True),
            ("_wt/review-api-v2-40", "review acme/api-v2#40", True),
            ("_wt/review-api-v20-40", "review api-v2#40", False),
            ("_wt/pr-40", "PR #40", True),
            ("_wt/pr-40", "fix (#40)", False),
            ("_wt/2x-40", "review 2x#40", True),
            ("_wt/review-shop-front-40", "review shop-front PR #40", True),
            ("_wt/review-shop-front-40", "review other-front PR #40", False),
            ("_wt/web-wt-ac-13-x", "AC-12 + AC-13", True),
            ("_wt/web-wt-ac-13-x", "phase-2 AC-13 form", True),
            ("_wt/web-wt-team-7-x", "review team-7#40", False),
            ("shop-2-wt-ac-12", "AC-12 form", True),
            ("_wt/web-wt-a2b-12", "A2B-12 form", True),
            ("_wt/web-wt-dark-mode", "dark mode", False),
        ]:
            with self.subTest(folder=folder, name=name):
                who, orphan = first(orphan_server(f"{W}/{folder}", agents=[session(name)]))
                self.assertEqual(orphan, not matched)
                if matched:
                    self.assertTrue(who.startswith(f"{name} (by folder"), who)

    def test_the_first_id_of_the_folder_wins(self):
        f = orphan_server(W + "/_wt/web-wt-ac-99-phase-2", agents=[session("phase-2 plan", 8), session("AC-99 form", 9)])
        self.assertEqual(first(f)[0], "AC-99 form (by folder, also named: phase-2 plan)")
        f = orphan_server(W + "/_wt/review-shop-front-40", agents=[session("review front#40", 8), session("review shop-front#40", 9)])
        self.assertEqual(first(f)[0], "review shop-front#40 (by folder, also named: review front#40)")

    def test_every_session_that_names_the_folder_is_said(self):
        f = orphan_server(W + "/shop-2-wt-ac-12", agents=[session("shop-2 release", 8), session("AC-12 form", 9)])
        self.assertEqual(first(f)[0], "shop-2 release (by folder, also named: AC-12 form)")
        f = orphan_server(W + "/_wt/api-40-2", agents=[session("review api#40", 8), session("review api-40#2", 9)])
        self.assertEqual(first(f)[0], "review api-40#2 (by folder, also named: review api#40)")

    def test_with_nested_roots_the_outer_one_counts(self):
        f = orphan_server(W + "/team-7/web", agents=[session("team-7 cleanup")])
        self.assertEqual(first(f, roots=[W, W + "/team-7"])[0], "team-7 cleanup (by folder)")

    def test_a_folder_outside_the_profile_is_unknown_not_orphan(self):
        want = ("unknown (folder outside the profile's folders)", False)
        f = orphan_server(W + "/_wt/ac-12-x", 3000, agents=[session("AC-12 form")])
        self.assertEqual(first(f, roots=[], shared=""), want)
        docker = containers(W + "/_wt/ac-12-x", ports="0.0.0.0:3000->80/tcp")
        self.assertEqual(first(published(docker, 3000), roots=[], shared=""), want)

    def test_a_match_by_a_later_id_is_said(self):
        f = orphan_server(W + "/_wt/web-wt-ac-99-phase-2", agents=[session("phase-2 plan")])
        self.assertEqual(first(f)[0], "phase-2 plan (by folder, but nobody names ac-99)")

    def test_the_name_of_a_root_is_not_an_id(self):
        root = "/nowhere/team-7"
        self.assertTrue(first(orphan_server(root + "/web", agents=[session("team-7 cleanup")]), roots=[root])[1])

    def test_orphan_texts(self):
        self.assertEqual(first(orphan_server(W + "/web"))[0],
                         "ORPHAN (parent chain dead to launchd; no session of this account matches the folder)")
        self.assertEqual(first(orphan_server(W + "/_wt/web-wt-ac-12-x"))[0],
                         "ORPHAN (parent chain dead to launchd; no live session of this account names ac-12; "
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

    def test_a_listed_session_counts_whatever_its_command_is(self):
        f = Fake(listeners=[("node", 500, 3000)], procs={500: proc(300, "node"), 300: proc(1, "/nowhere/claude-2.1")},
                 cwds={500: W + "/x"}, agents=[session("AC-1 form", 300)])
        self.assertEqual(first(f), ("AC-1 form", False))

    def test_unnamed_session_on_chain(self):
        f = Fake(listeners=[("node", 500, 3000)], procs={500: proc(300, "node"), 300: proc(1, "claude")}, cwds={500: W + "/x"},
                 agents=[session(None, 300)])
        self.assertEqual(first(f), ("unnamed session pid 300", False))

    def test_agents_unavailable_is_unknown_not_orphan(self):
        rows, missing = collect(orphan_server(W + "/web", down=down("claude")))
        self.assertEqual((rows[0]["orphan"], rows[0]["holder"]), (False, "unknown (claude agents unavailable)"))
        self.assertEqual(missing[0], "claude agents")

    def test_sessions_of_another_shape_are_not_readable(self):
        for agents in ({"error": "x"}, [{"name": "AC-12 form"}], ["x"]):
            with self.subTest(agents=agents):
                f = orphan_server(W + "/web")
                f.agents = agents
                self.assertIn("claude agents", collect(f)[1])
                self.assertFalse(first(f)[1])

    def test_a_folder_that_cannot_be_read_is_unknown_and_named(self):
        rows, missing = collect(orphan_server(W + "/web", down=one_lsof))
        self.assertEqual((rows[0]["holder"], rows[0]["orphan"]), ("unknown (folder not readable)", False))
        self.assertIn("lsof", missing)
        rows, missing = collect(orphan_server(W + "/web", 9999, down=one_lsof))
        self.assertEqual(rows, [])
        self.assertIn("lsof", missing)

    def test_one_live_process_without_a_folder_names_lsof(self):
        f = Fake(listeners=[("a", 500, 9999), ("b", 501, 3000)], procs={500: proc(1, "a"), 501: proc(1, "b")}, cwds={501: W})
        self.assertEqual([r["resource"] for r in collect(f)[0]], [":3000"])
        self.assertIn("lsof", collect(f)[1])
        del f.procs[500]
        self.assertNotIn("lsof", collect(f)[1])

    def test_half_an_answer_is_named(self):
        self.assertIn("ps", collect(orphan_server(W, down=down("ps", "-axo", "pid=,command=")))[1])
        whole = orphan_server(W)
        self.assertIn("lsof", collect(lambda argv: (not one_lsof(argv), whole(argv)[1]))[1])

    def test_ps_unavailable_is_unknown_not_orphan(self):
        rows, missing = collect(orphan_server(W + "/web", down=down("ps")))
        self.assertEqual((rows[0]["holder"], rows[0]["orphan"]), ("unknown (ps unavailable)", False))
        self.assertIn("ps", missing)
        f = orphan_server(W + "/_wt/web-wt-ac-12-x", agents=[session("AC-12 form")], down=down("ps"))
        self.assertEqual(first(f), ("AC-12 form (by folder)", False))

    def test_a_process_that_ended_meanwhile_is_unknown(self):
        self.assertEqual(first(Fake(listeners=[("node", 500, 3000)], cwds={500: W})),
                         ("unknown (a parent process ended meanwhile)", False))

    def test_a_folder_with_an_accent(self):
        f = orphan_server("/nowhere/dise\\xc3\\xb1o/_wt/web-wt-ac-12-x", 9999, agents=[session("AC-12 form")])
        self.assertEqual(first(f, roots=["/nowhere/diseño"]), ("AC-12 form (by folder)", False))
        self.assertEqual(collect(f, roots=["/nowhere/diseño"])[0][0]["cwd"], "/nowhere/diseño/_wt/web-wt-ac-12-x")
        f = orphan_server("/nowhere/a\\\\xc3", 9999)
        self.assertEqual(collect(f, roots=["/nowhere"])[0][0]["cwd"], "/nowhere/a\\xc3")


class Shared(unittest.TestCase):
    def test_shared_whoever_runs_it(self):
        for label, fake in [
            ("container, nobody", Fake(docker=containers(SHARED))),
            ("listener, nobody", orphan_server(SHARED + "/src", 8000)),
            ("container, a session names its folder", Fake(docker=containers(SHARED), agents=[session("AC-1")])),
        ]:
            with self.subTest(label):
                self.assertEqual(first(fake), ("shared stack (never stop)", False))

    def test_who_runs_something_below_the_shared_folder_is_named(self):
        procs = {500: proc(300, "py"), 300: proc(1, "claude")}
        for cwd in (SHARED, SHARED + "/src"):
            f = Fake(listeners=[("py", 500, 8000)], cwds={500: cwd}, procs=procs, agents=[session("AC-1", 300)])
            self.assertEqual(first(f), ("AC-1", False))
        f = orphan_server(SHARED + "/_wt/ac-12-x", agents=[session("AC-12 form")])
        self.assertEqual(first(f)[0], "AC-12 form (by folder)")

    def test_another_compose_project_below_the_shared_folder_is_not_shared(self):
        f = Fake(docker=containers(SHARED + "/_wt/ac-12-x"), agents=[session("AC-12 form")])
        self.assertEqual(first(f), ("AC-12 form (by folder)", False))
        self.assertEqual(first(Fake(docker=containers(SHARED + "/tools"))),
                         ("unknown (below the shared stack, not its own project)", False))

    def test_the_id_of_the_shared_folder_itself_names_nobody(self):
        f = orphan_server(W + "/api-2/src", agents=[session("api-2 cleanup")])
        self.assertEqual(first(f, shared=W + "/api-2")[0], turns.SHARED)

    def test_shared_outside_the_roots_is_still_listed(self):
        self.assertEqual(first(Fake(docker=containers("/nowhere/infra")), shared="/nowhere/infra")[0], turns.SHARED)

    def test_a_neighbour_folder_is_not_shared(self):
        self.assertTrue(first(Fake(docker=containers(SHARED + "-old")))[1])

    def test_no_shared_stack(self):
        self.assertTrue(first(Fake(docker=containers(SHARED)), shared="")[1])


class Published(unittest.TestCase):
    """A port that a container publishes is held by whoever holds the container."""

    def test_the_port_has_the_holder_of_its_project(self):
        docker = (containers(SHARED, "api-1", ports="0.0.0.0:8000->8000/tcp, [::]:8000->8000/tcp")
                  + containers(W + "/_wt/web-wt-ac-12-x", "form-1", ports="127.0.0.1:3000-3001->80-81/tcp, 9000/tcp"))
        got = holders(published(docker, 3000, 3001, 8000, agents=[session("AC-12 form")]), ports={3000, 3001, 8000})
        self.assertEqual([got[p] for p in (":3000", ":3001", ":8000")], ["AC-12 form (by folder)"] * 2 + [turns.SHARED])

    def test_the_row_names_the_container(self):
        rows = collect(published(containers(W + "/web", "web-1", ports="0.0.0.0:3000->80/tcp"), 3000))[0]
        r = next(r for r in rows if r["resource"] == ":3000")
        self.assertTrue(r["command"].startswith("container web-1; /Applications/Docker.app"), r)
        self.assertEqual((r["cwd"], r["orphan"]), ("/nowhere/docker/data / " + W + "/web", True))

    def test_a_container_without_a_project_is_not_an_orphan(self):
        loose = [{"Names": "loose", "Labels": "", "Ports": "0.0.0.0:3000->80/tcp"}]
        self.assertEqual(holders(published(loose, 3000))[":3000"], "n/a (no compose label)")

    def test_docker_unavailable_is_unknown(self):
        for cwd in ("/nowhere/docker/data", W):
            f = published(None, 3000)
            f.cwds[800] = cwd
            self.assertEqual(first(f), ("unknown (docker unavailable)", False))

    def test_docker_started_from_a_folder_or_a_session_still_names_the_container(self):
        for cwd, parent, want in [(W, 1, turns.SHARED), (W + "/_wt/ac-12-x", 1, "AC-12 form (by folder) / " + turns.SHARED),
                                  ("/nowhere/x", 300, "AC-12 form / " + turns.SHARED)]:
            with self.subTest(cwd=cwd):
                f = published(containers(SHARED, ports="0.0.0.0:3000->80/tcp"), 3000, agents=[session("AC-12 form", 300)])
                f.cwds[800], f.procs = cwd, {800: proc(parent, "docker"), 300: proc(1, "claude")}
                r = next(r for r in collect(f)[0] if r["resource"] == ":3000")
                self.assertEqual((r["holder"], r["orphan"]), (want, False))

    def test_a_process_beside_the_container_keeps_its_own_data(self):
        f = published(containers(SHARED, ports="0.0.0.0:3000->80/tcp"), 3000)
        f.listeners.append(("node", 500, 3000))
        f.procs[500], f.cwds[500] = proc(1, "node", "node server.js"), "/nowhere/else"
        r = next(r for r in collect(f)[0] if r["pid"] == 500)
        self.assertEqual((r["command"], r["cwd"], r["started"]),
                         ("container web-1; node server.js", "/nowhere/else / " + SHARED, "Tue Nov 24 14:04:00 2026"))

    def test_one_held_project_is_enough_for_the_port(self):
        docker = containers(W + "/web", "a", ports="127.0.0.1:3000->80/tcp") + containers(SHARED, "b", ports="10.0.0.1:3000->80/tcp")
        r = next(r for r in collect(published(docker, 3000))[0] if r["resource"] == ":3000")
        self.assertEqual((r["holder"], r["orphan"]), (turns.SHARED, False))

    def test_other_ports_of_the_container_do_not_count(self):
        for ports in ("0.0.0.0:3999->3000/tcp", "3000/tcp", "0.0.0.0:3000->3000/udp"):
            with self.subTest(ports=ports):
                self.assertNotIn(turns.SHARED, holders(published(containers(SHARED, ports=ports), 3000))[":3000"])

    def test_a_server_of_a_project_beside_a_container_names_both(self):
        docker = containers(SHARED, ports="0.0.0.0:3000->80/tcp")
        f = orphan_server(W + "/_wt/web-wt-ac-12-x", 3000, docker=docker, agents=[session("AC-12 form")])
        self.assertEqual(holders(f)[":3000"], "AC-12 form (by folder) / " + turns.SHARED)

    def test_two_projects_on_one_port_are_both_named(self):
        docker = (containers(SHARED, "a", ports="127.0.0.1:3000->80/tcp")
                  + containers(W + "/_wt/web-wt-ac-12-x", "b", ports="10.0.0.1:3000->80/tcp"))
        got = holders(published(docker, 3000, agents=[session("AC-12 form")]))[":3000"]
        self.assertEqual(got, "AC-12 form (by folder) / " + turns.SHARED)


class Listed(unittest.TestCase):
    def test_which_listeners_count(self):
        f = Fake(listeners=[("a", 1, 7000), ("b", 2, 5555), ("c", 3, 3000), ("d", 4, 5556), ("e", 5, 5557)],
                 procs={n: proc(1, "x") for n in range(1, 6)},
                 cwds={1: "/Applications/x", 2: W + "/tool", 3: "/Applications/x", 4: W, 5: W + "-other"}, docker=[])
        self.assertEqual(sorted(holders(f)), [":3000", ":5555", ":5556"])

    def test_session_own_listener_is_skipped(self):
        f = Fake(listeners=[("claude", 300, 50000), ("node", 500, 3000), ("2.1", 4242, 55000)],
                 procs={300: proc(1, "/nowhere/claude-2.1"), 500: proc(300, "node"), 4242: proc(1, "/nowhere/bin/claude")},
                 cwds={300: W, 500: W + "/x", 4242: W}, agents=[session("s", 300)])
        self.assertEqual([r["resource"] for r in collect(f)[0]], [":3000"])

    def test_a_watched_port_held_by_a_session_itself_is_listed(self):
        f = Fake(listeners=[("claude", 300, 3000), ("claude", 300, 50000)], procs={300: proc(1, "claude")}, cwds={300: W},
                 agents=[session("AC-1 form", 300)])
        self.assertEqual(holders(f), {":3000": "AC-1 form"})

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
        self.assertEqual(first(Fake(sims=SIM))[0], "unknown (nothing listens on :8081; Metro may use another port)")
        self.assertEqual(first(Fake(sims=SIM, down=down("lsof")))[0], "unknown (lsof unavailable)")


    def test_two_metro_listeners(self):
        two = {"listeners": [("node", 500, 8081), ("node", 700, 8081)], "cwds": {500: W + "/x", 700: W + "/y"}, "sims": SIM}
        procs = {500: proc(300, "node"), 300: proc(1, "claude"), 700: proc(1, "node")}
        got = holders(Fake(procs=procs, agents=[session("AC-1 mobile", 300)], **two))
        self.assertEqual(got["simulator Phone U-1"], "unknown (2 listeners on :8081: held by AC-1 mobile; ORPHAN pid 700)")
        procs[700] = proc(300, "node")
        got = holders(Fake(procs=procs, agents=[session("AC-1 mobile", 300)], **two))
        self.assertEqual(got["simulator Phone U-1"], "Metro :8081 held by AC-1 mobile")

    def test_output_that_cannot_be_read_is_named(self):
        for text in ("", "not json", "[]", '{"devices": null}'):
            with self.subTest(text=text):
                self.assertIn("simctl", collect(Fake(sims=text))[1])
        self.assertIn("docker", collect(Fake(docker=["not an object"]))[1])

    def test_a_folder_written_with_other_capitals(self):
        tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "Api/_wt/web-wt-ac-12-x").mkdir(parents=True)
        if not (tmp / "api").exists():
            self.skipTest("this disk tells capitals apart")
        self.assertEqual(first(Fake(docker=containers(str(tmp / "api"))), roots=[], shared=str(tmp / "Api"))[0], turns.SHARED)
        f = orphan_server(str(tmp / "api/_wt/web-wt-ac-12-x"), 9999, agents=[session("AC-12 form")])
        self.assertEqual(first(f, roots=[str(tmp / "Api")])[0], "AC-12 form (by folder)")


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
        self.assertEqual(self.out(Fake(sims={}, docker=None))[-2:], ["nothing seen in what could be read", "unavailable: docker"])
        self.assertEqual(self.out(Fake(sims={}, docker=[]))[-1], "no shared resource in use")

    def test_hidden_compose_projects_are_counted(self):
        self.profile({"ports": ["3000"]})
        f = Fake(sims={}, docker=containers(W + "/web", "a", "b") + containers(W + "/api", "c"))
        self.assertEqual(self.out(f)[-2:], ["nothing in use on what the profile names",
                                            "not shown: 2 compose projects outside the profile's folders"])
        self.assertEqual(json.loads("\n".join(self.out(f, "--json")))["hidden_compose_projects"], 2)

    def test_json_names_what_could_not_be_read(self):
        self.profile({"ports": ["3000"]})
        self.assertEqual(json.loads("\n".join(self.out(Fake(docker=None), "--json")))["unavailable"], ["docker", "simctl"])

    def test_run_as_a_script_without_a_profile(self):
        r = subprocess.run([sys.executable, "-I", ROOT / "scripts/turns.py"], capture_output=True, text=True, cwd=self.project)
        self.assertEqual((r.returncode, r.stderr, len(r.stdout.splitlines())), (0, "", 1))


class Run(unittest.TestCase):
    def test_a_command_that_cannot_answer_is_not_ok(self):
        self.assertEqual(turns.run(["/nowhere/docker"]), (False, ""))
        self.assertFalse(turns.run(["sh", "-c", "echo daemon down >&2; exit 1"])[0])
        self.assertFalse(turns.run(["sh", "-c", "exit 1"])[0])

    def test_lsof_exits_1_when_it_finds_nothing(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        for body, ok in [("exit 1", True), ("echo no permission >&2; exit 1", False)]:
            (tmp / "lsof").write_text("#!/bin/sh\n" + body + "\n")
            (tmp / "lsof").chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{tmp}:{os.environ['PATH']}"}):
                self.assertEqual(turns.run(["lsof"])[0], ok)


if __name__ == "__main__":
    unittest.main()
