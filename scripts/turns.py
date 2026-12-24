#!/usr/bin/env python3
"""turns.py [--json]: who holds each shared local resource: listeners on the profile's ports or under its project roots,
compose projects, booted simulators. Holder: the session up the parent chain, else one whose name carries the id of a folder
on the path, else ORPHAN, listed first. Read-only: lsof, ps, docker ps, xcrun simctl, claude agents --json.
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
LABEL = re.compile(r"com\.docker\.compose\.project\.working_dir=([^,]*)")
ID = re.compile(r"([a-z]+)[-#]([0-9]+)")


def run(argv):
    """(ok, stdout); ok is False when the command cannot start or fails with an error message."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=30,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return False, ""
    return not (p.returncode != 0 and p.stderr.strip()), p.stdout


def ps(run, field, pid):
    return run(["ps", "-o", field + "=", "-p", str(pid)])[1].strip()


def listeners(run):
    ok, out = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
    found = {}
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) < 9 or not f[1].isdigit():
            continue
        m = re.search(r":(\d+)$", f[8])
        if m:
            found[(int(m.group(1)), int(f[1]))] = f[0]
    return ok, found


def cwd_of(run, pid):
    for line in run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])[1].splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""


def chain_session(run, pid, by_pid):
    """(session name or None, why the chain failed)."""
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        if os.path.basename(ps(run, "comm", pid)) == "claude":
            return by_pid.get(pid, f"unlisted claude pid {pid} (alive)"), ""
        pp = ps(run, "ppid", pid)
        if not pp.isdigit():
            break
        pid = int(pp)
    return None, "parent chain dead to launchd"


def under(path, folder):
    return bool(path and folder) and (path == folder or path.startswith(os.path.join(folder, "")))


def ids(text):
    """'AC-12 login' and 'x-wt-ac-12-login' both give {'ac-12'}; 'shop-front#40' and 'review-shop-front-40' give {'front-40'}."""
    return {f"{word}-{number}" for word, number in ID.findall(text.lower())}


def folder_ids(path, roots):
    """{id: folder that holds the folder naming it}, for the folders of the path below the outermost project root."""
    above = sorted((r for r in roots if under(path, r)), key=len)
    found = {}
    if above:
        parent = above[0]
        for part in pathlib.PurePath(os.path.relpath(path, parent)).parts:
            for i in ids(part):
                found.setdefault(i, parent)
            parent = os.path.join(parent, part)
    return found


def same_id_folders(parent, i):
    try:
        with os.scandir(parent) as entries:
            return sum(1 for e in entries if e.is_dir() and i in ids(e.name))
    except OSError:
        return 0


def holder(path, names, cfg, chain=(None, ""), agents_ok=True):
    """(holder, is orphan)."""
    if under(path, cfg["shared"]):
        return SHARED, False
    session, why = chain
    if session:
        return session, False
    if not agents_ok:
        return "unknown (claude agents unavailable)", False
    found = folder_ids(path, cfg["roots"])
    hits = [n for n in names if ids(n) & found.keys()]
    if hits:
        amb = ""
        for i in sorted(set().union(*map(ids, hits)) & found.keys()):
            n = same_id_folders(found[i], i)
            if n > 1:
                amb += f", ambiguous: {n} folders for {i}"
        return ", ".join(hits) + f" (by folder{amb})", False
    tail = (f"no live session names {', '.join(sorted(found))}; check your turn grants before proposing a stop" if found
            else "no session matches the folder")
    return f"ORPHAN ({why + '; ' if why else ''}{tail})", True


def row(resource, pid, command, started, cwd, who):
    return {"resource": resource, "pid": pid, "command": command[:50], "started": started, "cwd": cwd,
            "holder": who[0], "orphan": who[1]}


def real(path):
    return os.path.realpath(path) if path else ""


def collect(run, cfg):
    missing = []
    ok, agents = run(["claude", "agents", "--json"])
    try:
        sessions = [s for s in json.loads(agents) if isinstance(s, dict)]
    except (ValueError, TypeError):
        sessions = []
        ok = False
    agents_ok = ok
    if not ok:
        missing.append("claude agents")
    by_pid = {s["pid"]: s.get("name") or f"unnamed session pid {s['pid']}" for s in sessions if "pid" in s}
    names = [s["name"] for s in sessions if "pid" in s and s.get("name")]

    sim_ok, out = run(["xcrun", "simctl", "list", "devices", "booted", "-j"])
    try:
        sims = [d for devs in json.loads(out).get("devices", {}).values() for d in devs]
    except ValueError:
        sims = []
    ports = cfg["ports"] | ({METRO} if sims else set())

    rows, metro = [], None
    lsof_ok, found = listeners(run)
    if not lsof_ok:
        missing.append("lsof")
    cwds = {}
    for (port, pid), _ in sorted(found.items()):
        cwds.setdefault(pid, cwd_of(run, pid))
        path = real(cwds[pid])
        if port not in ports and not any(under(path, f) for f in [*cfg["roots"], cfg["shared"]]):
            continue
        if pid in by_pid or os.path.basename(ps(run, "comm", pid)) == "claude":
            continue
        who = holder(path, names, cfg, chain_session(run, pid, by_pid), agents_ok)
        rows.append(row(f":{port}", pid, ps(run, "command", pid), ps(run, "lstart", pid), cwds[pid], who))
        if port == METRO:
            metro = f"ORPHAN pid {pid}" if who[1] else f"held by {who[0]}"

    ok, out = run(["docker", "ps", "--format", "{{json .}}"])
    if not ok:
        missing.append("docker")
    groups = {}
    for line in out.splitlines():
        try:
            c = json.loads(line)
        except ValueError:
            continue
        m = LABEL.search(c.get("Labels", ""))
        groups.setdefault(m.group(1) if m else None, []).append(c.get("Names", "?"))
    for label, containers in groups.items():
        path = real(label)
        if path and not any(under(path, f) for f in [*cfg["roots"], cfg["shared"]]):
            continue
        who = holder(path, names, cfg, agents_ok=agents_ok) if path else ("n/a (no compose label)", False)
        rows.append(row("docker " + ", ".join(containers), "", "", "", label or "", who))

    if not sim_ok:
        missing.append("simctl")
    if metro:
        used_by = f"Metro :{METRO} {metro}"
    else:
        used_by = "no Metro holder" if lsof_ok else "unknown (lsof unavailable)"
    for d in sims:
        rows.append(row(f"simulator {d.get('name')} {d.get('udid')}", "", d.get("state", ""), "", "", (used_by, False)))
    rows.sort(key=lambda r: not r["orphan"])
    return rows, missing


def render(rows, missing):
    cols = ("resource", "pid", "command", "started", "cwd", "holder")
    data = [[c.upper() for c in cols]] + [[str(r[c]) for c in cols] for r in rows]
    w = [max(len(d[i]) for d in data) for i in range(len(cols))]
    lines = ["  ".join(v.ljust(w[i]) for i, v in enumerate(d)).rstrip() for d in data]
    if not rows:
        lines.append("nothing seen in what could be read" if missing else "no shared resource in use")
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
    rows, missing = collect(run, cfg)
    print(json.dumps({"rows": rows, "unavailable": missing}, indent=1) if "--json" in args else render(rows, missing))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
