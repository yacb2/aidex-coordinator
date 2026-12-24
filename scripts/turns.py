#!/usr/bin/env python3
"""turns.py [--json]: who holds each shared local resource: listeners on the profile's ports or under its project roots,
compose projects, booted simulators. Holder: the session up the parent chain, else one whose name carries the id of a folder
on the path, else ORPHAN, listed first. A port that a container publishes has the holder of its compose project.
Read-only: lsof, ps, docker ps, xcrun simctl, claude agents --json.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "hooks"))
import coordinator_profile as prof  # noqa: E402

METRO = 8081  # React Native's default: a booted simulator has no process of its own, so this listener tells who uses it
SHARED = "shared stack (never stop)"
OUTSIDE = "folder outside the profile's folders"
LABEL = re.compile(r"com\.docker\.compose\.project\.working_dir=([^,]*)")
PUBLISHED = re.compile(r":(\d+)(?:-(\d+))?->[\d-]+/tcp")
ESCAPED = re.compile(rb"\\(\\|x[0-9a-f]{2})")
TICKET = re.compile(r"(?<![a-z0-9])[a-z][a-z0-9]*-[0-9]+(?![a-z0-9])")
CHANGE = re.compile(r"([\w.-]*\w)\s?#([0-9]+)")
PULL = re.compile(r"([\w.-]*\w)\s+pr\s?#([0-9]+)")


def run(argv):
    """(ok, stdout). lsof also exits 1 when it finds nothing: only there, a failure without a message is an answer."""
    try:
        p = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=30,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return False, ""
    return p.returncode == 0 or (argv[0] == "lsof" and not p.stderr.strip()), p.stdout


def processes(run):
    """(ok, {pid: (parent pid, start, executable, command line)})."""
    ok, out = run(["ps", "-axo", "pid=,ppid=,lstart=,comm="])
    ok2, commands = run(["ps", "-axo", "pid=,command="])
    lines = {f[0]: f[1] for f in (line.split(None, 1) for line in commands.splitlines()) if len(f) == 2}
    found = {}
    for line in out.splitlines():
        f = line.split(None, 7)
        if len(f) == 8:
            found[int(f[0])] = (int(f[1]), " ".join(f[2:7]), f[7].strip(), lines.get(f[0], ""))
    return ok and ok2, found


def listeners(run):
    ok, out = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
    found = set()
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) < 9 or not f[1].isdigit():
            continue
        m = re.search(r":(\d+)$", f[8])
        if m:
            found.add((int(m.group(1)), int(f[1])))
    return ok, found


def folders_of(run, pids):
    """(ok, {pid: folder}). lsof writes a letter with an accent as \\xc3\\xb1, and a backslash twice."""
    if not pids:
        return True, {}
    ok, out = run(["lsof", "-a", "-p", ",".join(map(str, sorted(pids))), "-d", "cwd", "-Fn"])
    found, pid = {}, 0
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n"):
            raw = ESCAPED.sub(lambda m: b"\\" if m[1] == b"\\" else bytes([int(m[1][1:], 16)]), line[1:].encode())
            found[pid] = raw.decode(errors="replace")
    return ok, found


def chain_session(pid, procs, by_pid):
    """(session name or None, why the chain gives none, whether it was read to its end)."""
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        if pid in by_pid:
            return by_pid[pid], "", True
        if pid not in procs:
            return None, "a parent process ended meanwhile", False
        if os.path.basename(procs[pid][2]) == "claude":
            return f"unlisted claude pid {pid} (alive)", "", True
        pid = procs[pid][0]
    return None, "parent chain dead to launchd", True


def identity(path):
    try:
        st = os.stat(path)
        return st.st_dev, st.st_ino
    except (OSError, ValueError):
        return None


def below(path, folder):
    """The parts of the path below the folder, [] for the folder itself, None outside it. Also by file identity: a disk may
    ignore capitals."""
    if not path or not folder:
        return None
    here, want, parts = pathlib.PurePath(path), identity(folder), []
    while True:
        if str(here) == folder or (want and identity(here) == want):
            return parts
        if here.parent == here:
            return None
        parts.insert(0, here.name)
        here = here.parent


def refs(name):
    """How a folder would name the work of a session, and the tickets its name only mentions: 'AC-12 login' gives {'ac-12'},
    'review shop-front#40' {'shop-front-40'}, 'AC-12 phase-2' {'ac-12'} and {'phase-2'}."""
    name = name.lower()
    found = {f"{repo}-{number}" for pattern in (CHANGE, PULL) for repo, number in pattern.findall(name)}
    tickets = TICKET.findall(re.sub(r"[\w.-]+#[0-9]+", " ", name))
    found.update(tickets[:1])
    return found, set(tickets[1:]) - found


def place(ref, part):
    """Where the folder name has the ref as whole words, or -1."""
    m = re.search(rf"(?<![a-z0-9]){re.escape(ref)}(?![a-z0-9])", part.lower())
    return m.start() if m else -1


def same_ref_folders(parent, ref):
    try:
        with os.scandir(parent) as entries:
            return sum(1 for e in entries if e.is_dir() and place(ref, e.name) >= 0)
    except OSError:
        return 0


def by_folder(base, parts, names):
    """(text for the sessions that name a folder of the path, or "", the ids in the path). The id that comes first in the path
    wins, and the longest one at that place; the others are said too. A ticket that a session only mentions counts when it is
    the first id of the path."""
    own = [(n, m.start(), m[0]) for n, part in enumerate(parts) for m in TICKET.finditer(part.lower())]
    ids = list(dict.fromkeys(i for _, _, i in own))
    hits = []
    for name in names:
        main, mentioned = refs(name)
        for ref in main | mentioned:
            for n, part in enumerate(parts):
                at = place(ref, part)
                if at >= 0 and (ref in main or (n, at, ref) == own[0]):
                    hits.append((n, at, -len(ref), ref, name))
    if not hits:
        return "", ids
    hits.sort()
    n, at, _, ref, _ = hits[0]
    held = list(dict.fromkeys(h[4] for h in hits if h[:4] == hits[0][:4]))
    others = [name for name in dict.fromkeys(h[4] for h in hits) if name not in held]
    notes = f", also named: {', '.join(others)}" if others else ""
    if own and own[0][:2] < (n, at):
        notes += f", but nobody names {own[0][2]}"
    count = same_ref_folders(os.path.join(base, *parts[:n]), ref)
    if count > 1:
        notes += f", ambiguous: {count} folders for {ref}"
    return ", ".join(held) + f" (by folder{notes})", ids


def holder(path, names, cfg, compose=False, session=None, why="", unknown=""):
    """(holder, is orphan). `unknown` is the source that could not be read, if any: without it nobody is an orphan."""
    in_shared = below(path, cfg["shared"])
    if compose and in_shared == []:
        return SHARED, False
    if session:
        return session, False
    if in_shared is not None:
        base, parts = cfg["shared"], in_shared
    else:
        inside = [(r, p) for r in cfg["roots"] if (p := below(path, r)) is not None]
        base, parts = max(inside, key=lambda i: len(i[1]), default=("", None))  # the outermost root
        if parts is None:
            return f"unknown ({unknown or OUTSIDE})", False
    text, ids = by_folder(base, parts, names)
    if text:
        return text, False
    if in_shared is not None and not compose:
        return SHARED, False
    if in_shared is not None:
        unknown = unknown or "below the shared stack, not its own project"
    if unknown:
        return f"unknown ({unknown})", False
    tail = (f"no live session of this account names {', '.join(ids)}; check your turn grants before proposing a stop" if ids
            else "no session of this account matches the folder")
    return f"ORPHAN ({why + '; ' if why else ''}{tail})", True


def row(resource, pid, command, started, cwd, who):
    return {"resource": resource, "pid": pid, "command": command[:50], "started": started, "cwd": cwd,
            "holder": who[0], "orphan": who[1]}


def real(path):
    return os.path.realpath(path) if path else ""


def compose_projects(run):
    """(ok, {project folder, or None for a container without one: names}, {published port: [(project folder, name)]})."""
    ok, out = run(["docker", "ps", "--format", "{{json .}}"])
    projects, published = {}, {}
    for line in out.splitlines():
        try:
            c = json.loads(line)
            name, labels, ports = c.get("Names", "?"), c.get("Labels", ""), c.get("Ports", "")
        except (ValueError, AttributeError):
            ok = False
            continue
        m = LABEL.search(labels)
        label = m[1] if m else None
        projects.setdefault(label, []).append(name)
        for port in {n for a, b in PUBLISHED.findall(ports) for n in range(int(a), int(b or a) + 1)}:
            published.setdefault(port, []).append((label, name))
    return ok, projects, published


def simulators(run):
    ok, out = run(["xcrun", "simctl", "list", "devices", "booted", "-j"])
    try:
        return ok, [d for devs in json.loads(out)["devices"].values() for d in devs]
    except (ValueError, AttributeError, KeyError, TypeError):
        return False, []


def metro_text(metro, lsof_ok):
    if not metro:
        return (f"unknown (nothing listens on :{METRO}; Metro may use another port)" if lsof_ok else "unknown (lsof unavailable)")
    if len(metro) > 1:
        return f"unknown ({len(metro)} listeners on :{METRO}: {'; '.join(metro)})"
    return f"Metro :{METRO} {metro[0]}"


def collect(run, cfg):
    """(rows, sources that could not be read, how many compose projects are outside the profile's folders)."""
    agents_ok, agents = run(["claude", "agents", "--json"])
    try:
        by_pid = {s["pid"]: s.get("name") for s in json.loads(agents)}
    except (ValueError, TypeError, KeyError):
        agents_ok, by_pid = False, {}
    names = [name for name in by_pid.values() if name]
    by_pid = {pid: name or f"unnamed session pid {pid}" for pid, name in by_pid.items()}
    no_agents = "" if agents_ok else "claude agents unavailable"

    sim_ok, sims = simulators(run)
    ports = cfg["ports"] | ({METRO} if sims else set())

    def in_view(path):
        return any(below(path, f) is not None for f in [*cfg["roots"], cfg["shared"]])

    docker_ok, projects, published = compose_projects(run)
    held = {label: holder(real(label), names, cfg, compose=True, unknown=no_agents) for label in projects if label}
    held[None] = "n/a (no compose label)", False

    lsof_ok, found = listeners(run)
    pids = {pid for _, pid in found}
    folders_ok, folders = folders_of(run, pids)
    ps_ok, procs = processes(run)
    lsof_ok = lsof_ok and folders_ok and not any(pid in procs for pid in pids - folders.keys())

    rows, metro = [], []
    for port, pid in sorted(found):
        cwd = folders.get(pid, "")
        path = real(cwd)
        _, started, executable, command = procs.get(pid, (0, "", "", ""))
        if port not in ports and (not in_view(path) or pid in by_pid or os.path.basename(executable) == "claude"):
            continue
        session, why, whole = chain_session(pid, procs, by_pid)
        unknown = ("ps unavailable" if not ps_ok else no_agents or (why if not whole else "")
                   or ("" if path else "folder not readable") or ("" if docker_ok else "docker unavailable"))
        who = holder(path, names, cfg, session=session, why=why, unknown=unknown)
        if port in published:
            # The process is Docker, or a server beside it: the container counts, and the process only when it is held itself.
            whos = {held[label] for label, _ in published[port]}
            if not who[1] and not who[0].startswith("unknown"):
                whos.add(who)
            whos = {w for w in whos if not w[1]} or whos
            who = " / ".join(sorted(w for w, _ in whos)), all(orphan for _, orphan in whos)
            command = "container " + ", ".join(name for _, name in published[port]) + "; " + command
            cwd = " / ".join([cwd, *sorted({label for label, _ in published[port] if label})])
        rows.append(row(f":{port}", pid, command, started, cwd, who))
        if port == METRO:
            text = f"ORPHAN pid {pid}" if who[1] else f"held by {who[0]}"
            if text not in metro:
                metro.append(text)

    hidden = 0
    for label, containers in projects.items():
        if label and not in_view(real(label)):
            hidden += 1
            continue
        rows.append(row("docker " + ", ".join(containers), "", "", "", label or "", held[label]))
    for d in sims:
        rows.append(row(f"simulator {d.get('name')} {d.get('udid')}", "", d.get("state", ""), "", "",
                        (metro_text(metro, lsof_ok), False)))
    rows.sort(key=lambda r: not r["orphan"])
    sources = [("claude agents", agents_ok), ("lsof", lsof_ok), ("ps", ps_ok), ("docker", docker_ok), ("simctl", sim_ok)]
    return rows, [name for name, ok in sources if not ok], hidden


def render(rows, missing, hidden):
    cols = ("resource", "pid", "command", "started", "cwd", "holder")
    data = [[c.upper() for c in cols]] + [[str(r[c]) for c in cols] for r in rows]
    w = [max(len(d[i]) for d in data) for i in range(len(cols))]
    lines = ["  ".join(v.ljust(w[i]) for i, v in enumerate(d)).rstrip() for d in data]
    if not rows:
        lines.append("nothing seen in what could be read" if missing else
                     "nothing in use on what the profile names" if hidden else "no shared resource in use")
    if hidden:
        lines.append(f"not shown: {hidden} compose project{'s' * (hidden > 1)} outside the profile's folders")
    if missing:
        lines.append("unavailable: " + ", ".join(missing))
    return "\n".join(lines)


def settings():
    """What to look at, from the profile; a ProfileError is the one line that says why there is nothing."""
    path = prof.path_of({})
    if not prof.exists(path):
        raise prof.ProfileError(f"nothing to look at, no profile at {path}")
    p = prof.load(path)

    def folder(value):
        return real(os.path.join(path.parents[2], os.path.expanduser(value))) if value else ""

    cfg = {"ports": {int(n) for n in p["ports"]}, "roots": [folder(r) for r in p["project_roots"] if r],
           "shared": folder(p["shared_stack"])}
    if not cfg["ports"] and not cfg["roots"]:
        raise prof.ProfileError(f"nothing to look at, {path} names no 'ports' and no 'project_roots'")
    return cfg


def main(args, run=run):
    try:
        cfg = settings()
    except prof.ProfileError as e:
        print(f"turns: {e}")
        return 0
    rows, missing, hidden = collect(run, cfg)
    print(json.dumps({"rows": rows, "unavailable": missing, "hidden_compose_projects": hidden}, indent=1) if "--json" in args
          else render(rows, missing, hidden))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
