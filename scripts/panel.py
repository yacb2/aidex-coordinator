#!/usr/bin/env python3
"""panel.py: what the hooks module (hooks/register.tsx) asks. It draws nothing; every answer is one JSON object.

  panel.py who <session id>            kind (coordinator, worker, named, none), name, live coordinator, event names, to-dos, tags.sh
  panel.py data [sessions|day]         what the pane shows, from sweep.py and day.py, each with its own error
  panel.py data status                 what the profile's status_command prints, for the foot of the pane
  panel.py address <to> <event>        where a report to <to> goes: a coordinator that handed off is replaced by the current one
  panel.py todo add|close|check [json] the profile's todo_command

Exit: 0 answered (a source of data that failed is in the answer), 1 cannot, 2 wrong call.
"""
import fcntl
import hashlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import day  # noqa: E402
import sweep  # noqa: E402
import turns  # noqa: E402

SOCKET = re.compile(r"uds:.*/(\d+)\.sock$")
# Seconds, below what the module waits for panel.py. day.py may run its day_command (90) and then its own list, whose slowest part
# is the sweep (120), so its limit is above the two.
TIMEOUTS = {"sweep.py": 50, "day.py": 240}
TODO_TIMEOUT = 280
STATUS_TIMEOUT = 60
LOCK_WAIT, KEPT = 20, 300  # seconds: how long a second reader of the day waits, and how old the last result it takes may be


class Unread(Exception):
    """Who is live cannot be told. It is not the same as a session with no name."""


def profile():
    path = prof.path_of({})
    if not prof.exists(path):
        raise prof.ProfileError(f"no profile at {path}")
    return path, prof.load(path)


def live():
    """The sessions of the registry whose process is the one that wrote the entry, named by a person."""
    ok, procs = turns.processes(sweep.run_utc)
    if not ok:
        raise Unread("ps failed, so no session can be told alive")
    found = []
    for f in sorted((prof.config() / "sessions").glob("*.json")):
        s = sweep.record(f)
        if s is None and f.stem.isdigit() and int(f.stem) in procs and os.path.basename(procs[int(f.stem)][2]) == "claude":
            raise Unread(f"the registry file of a live claude cannot be read: {f.name}")
        if s and s.get("pid") in procs and procs[s["pid"]][1] == " ".join(str(s.get("procStart")).split()):
            if s.get("nameSource") == "user" and isinstance(s.get("name"), str) and s["name"]:
                found.append(s)
    return found


def rank(name):
    m = re.search(r"\((\d+)\)$", name)
    return int(m[1]) if m else 0


def coordinators(p, sessions):
    return [s for s in sessions if prof.kind(p, s["name"]) == "coordinator"]


def folder_of(s):
    return turns.real(str(s.get("cwd") or ""))


def highest(sessions):
    return max(sessions, key=lambda s: rank(s["name"]), default=None)


def coordinator_of(path, p, sessions):
    """(the coordinator of this project, why there is none). Another project may use the same name: one in the project or under
    its project_roots wins; else one from elsewhere, when they all have one folder."""
    found = coordinators(p, sessions)
    project = turns.real(str(path.parents[2]))
    roots = [project, *(prof.folder(path, r) for r in p["project_roots"])]
    mine = [s for s in found if any(turns.below(folder_of(s), r) is not None for r in roots)]
    pool = mine or found
    if len({folder_of(s) for s in pool}) > 1:
        pool = [s for s in mine if folder_of(s) == project]
        if len({folder_of(s) for s in pool}) != 1:
            return None, "the coordinator name is live in more than one folder, none of them this project's"
    return highest(pool), ""


def event_names(path, p):
    """{name as a report may write it: the plugin's name}."""
    folders = (ROOT / "events/coordinator", path.with_suffix("") / "events/coordinator")
    names = {f.stem: f.stem for folder in folders for f in sorted(folder.glob("*.md"))}
    for general, own in p["event_names"].items():
        names.update({general: general, own: general})
    return names


def who(session_id):
    try:
        path, p = profile()
    except prof.ProfileError as e:
        return {"kind": "none", "reason": str(e)}
    sessions = live()
    name = next((s["name"] for s in sessions if s.get("sessionId") == session_id), "")
    if not name:
        return {"kind": "none", "reason": "this session has no name"}
    center, why = coordinator_of(path, p, sessions)
    # A name alone cannot say which is meant when another session, of another project, has it too.
    shared = center and sum(s["name"] == center["name"] for s in sessions) > 1
    tags = prof.folder(path, p["window_commands"])
    tags = os.path.join(tags, "tags.sh") if tags else ""
    return {"kind": prof.kind(p, name), "name": name, "coordinator": center["name"] if center else "", "coordinatorWhy": why,
            "coordinatorId": str(center.get("sessionId") or "") if shared else "",
            "events": event_names(path, p),
            "todo": bool(p["todo_command"]), "status": bool(p["status_command"]), "rows": p["pane_sessions"] == "rows",
            "prompts": str(prof.config() / "tmp/coordinator-prompts"),
            "drafts": str(prof.config() / "tmp/coordinator-drafts"),
            "inbox": str(prof.config() / "tmp/coordinator-inbox") if p["inbox"] is True else "",
            "tags": tags if os.path.isfile(tags) else ""}


def address(to, event):
    path, p = profile()
    sessions = live()
    center = coordinator_of(path, p, sessions)[0]
    pid = m[1] if (m := SOCKET.search(to)) else None
    reached = [s for s in sessions if to in (s["name"], s.get("sessionId")) or str(s["pid"]) == pid]
    found = coordinators(p, reached)
    named = prof.kind(p, to) == "coordinator"  # a name a coordinator had before a handoff
    if center:
        # What reaches a coordinator of this project's folder stays, unless a later one took over.
        here = [s for s in found if folder_of(s) == folder_of(center)]
        if here:
            stays = rank(here[0]["name"]) >= rank(center["name"])
            return {"to": to if stays else center["name"], "coordinator": True}
        # An address that nobody has any more; a finding may be for any session.
        gone = not reached and pid and event != "FOUND"
        if found or named or gone:
            return {"to": center["name"], "coordinator": True}
    return {"to": to, "coordinator": bool(found) or named}


def day_lock():
    return prof.config() / f"tmp/coordinator-day-{hashlib.sha1(str(prof.path_of({})).encode()).hexdigest()[:12]}.lock"


def take_day_lock():
    """The open lock, or None when another run keeps it past the wait."""
    day_lock().parent.mkdir(parents=True, exist_ok=True)
    lock = open(day_lock(), "a")
    end = time.monotonic() + LOCK_WAIT
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            if time.monotonic() > end:
                lock.close()
                return None
            time.sleep(0.1)


def kept_day():
    """What the last run of day.py gave, when it is recent."""
    kept = sweep.record(day_lock().with_suffix(".json")) or {}
    if isinstance(kept.get("at"), (int, float)) and time.time() - kept["at"] < KEPT:
        return 0, str(kept.get("out") or ""), ""
    return 1, "", "a read of the day is still running"


def keep_day(out):
    path = day_lock().with_suffix(".json")
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"at": time.time(), "out": out}))
    tmp.replace(path)


def in_group(argv, timeout, **options):
    """(exit code, stdout, stderr) of a command in its own process group, ended whole at the limit; None when it reached it."""
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                             start_new_session=True, **options)
    try:
        out, err = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.communicate()
        return None
    return child.returncode, out, err


def run_script(script):
    """(exit code, stdout, stderr) of a script of this plugin, asked for JSON. It runs in its own process group, ended whole at
    the limit. day.py also keeps a lock while it lives, also past the end of this process: no second one is started."""
    lock = None
    try:
        if script == "day.py":
            lock = take_day_lock()
            if lock is None:
                return kept_day()
        ran = in_group([sys.executable, "-I", str(HERE / script), "--json"], TIMEOUTS[script],
                       pass_fds=(lock.fileno(),) if lock else ())
        if ran is None:
            return 1, "", f"{script} did not end in {TIMEOUTS[script]} s"
        if lock and ran[0] == 0:
            keep_day(ran[1])
        return ran
    except OSError as e:
        return 1, "", str(e)
    finally:
        if lock:
            lock.close()


def last_line(*texts):
    return next((t.strip().split("\n")[-1][:200] for t in texts if t.strip()), "")


def sweep_data():
    code, out, err = run_script("sweep.py")
    if code:
        return {"error": last_line(err, out) or f"sweep.py ended with {code}"}
    try:
        swept = json.loads(out)
        p = profile()[1]
        own = p["event_names"]
        out = [s["name"] for s in swept["sessions"] if sweep.left_out(s, p)]
        keys = ("name", "id", "status", "waitingFor", "updatedAt", "text", "textAt", "ownerAt", "report", "error", "waitsOn", "partial", "lastText", "lastTextAt")
        sessions = [{**{k: s.get(k) for k in keys},
                     "questions": [{"event": e, "label": own.get(e, e), "body": q["body"], "at": q["at"]}
                                   for e, q in s["questions"].items()],
                     "asks": [{"group": g, "at": r["at"], "text": r["text"]} for g, r in day.session_rows([s], own)]}
                    for s in swept["sessions"] if not sweep.left_out(s, p)]
        return {"sessions": sessions, "leftOut": out, "detached": swept["detached"], "unreadable": swept["unreadable"]}
    except (ValueError, KeyError, TypeError, AttributeError, prof.ProfileError) as e:
        return {"error": f"sweep.py gave what cannot be read: {type(e).__name__}: {e}"[:200]}


def day_data():
    """A day_command may print JSON with `classes`, or plain text; day.py's own shape has `groups`."""
    code, out, err = run_script("day.py")
    if code:
        return {"error": last_line(err, out) or f"day.py ended with {code}"}
    if not out.strip():
        return {"error": "day.py said nothing"}
    try:
        value = json.loads(out)
    except ValueError:
        value = None
    if isinstance(value, dict) and isinstance(value.get("classes"), list):
        return {"app": value}
    try:
        # Rows of sessions are left out: the sweep, which is read more often, gives them.
        rows = [r for r in value["groups"]["owner"] if r["url"] or r["where"] == "tracker"]
        return {"rows": rows, "unavailable": value["unavailable"]}
    except (KeyError, TypeError):
        return {"lines": out.rstrip("\n").split("\n")}


def status_data():
    """The JSON object that the status_command printed, or why there is none. The module reads its fields."""
    path, p = profile()
    if not p["status_command"]:
        return {"error": "the profile names no status_command"}
    try:
        ran = in_group(p["status_command"], STATUS_TIMEOUT, cwd=path.parents[2])
    except (OSError, ValueError) as e:
        return {"error": str(e)[:200]}
    if ran is None:
        return {"error": f"status_command did not end in {STATUS_TIMEOUT} s"}
    code, out, err = ran
    try:
        value = json.loads(out)
    except ValueError:
        value = None
    if isinstance(value, dict) and value.get("error"):
        return {"error": str(value["error"])[:200]}
    if code:
        return {"error": last_line(err, out) or f"status_command ended with {code}"}
    if not isinstance(value, dict):
        return {"error": "status_command printed no JSON object"}
    return value


def data(part):
    parts = {"sessions": ("sweep", sweep_data), "day": ("day", day_data)}
    return {key: read() for name, (key, read) in parts.items() if part in ("", name)}


def todo(args):
    path, p = profile()
    if not p["todo_command"]:
        raise prof.ProfileError("the profile names no todo_command")
    try:
        r = subprocess.run([*p["todo_command"], *args], capture_output=True, encoding="utf-8", errors="replace",
                           timeout=TODO_TIMEOUT, cwd=path.parents[2])
    except (OSError, subprocess.SubprocessError) as e:
        return {"error": str(e)[:200]}
    try:
        value = json.loads(r.stdout)
    except ValueError:
        value = None
    if isinstance(value, dict) and value.get("error"):
        return {"error": str(value["error"])[:200]}
    if r.returncode or not isinstance(value, dict):
        return {"error": last_line(r.stderr, r.stdout) or "todo_command gave no JSON object"}
    return value


def main(argv):
    verb, args = argv[0] if argv else "", argv[1:]
    try:
        if verb == "who" and len(args) == 1:
            out = who(args[0])
        elif verb == "data" and args == ["status"]:
            out = {"status": status_data()}
        elif verb == "data" and args in ([], ["sessions"], ["day"]):
            out = data(args[0] if args else "")
        elif verb == "address" and len(args) == 2:
            out = address(*args)
        elif verb == "todo" and args and args[0] in ("add", "close", "check") and len(args) <= 2:
            out = todo(args)
        else:
            print("usage: panel.py who <id> | data [sessions|day|status] | address <to> <event> | todo add|close|check [json]", file=sys.stderr)
            return 2
    except (prof.ProfileError, Unread) as e:
        out = {"error": str(e)}
    print(json.dumps(out))
    return 1 if verb in ("todo", "address") and "error" in out else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
