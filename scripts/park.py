#!/usr/bin/env python3
"""park.py: a worker that waits on others records what wakes it, and its process ends once its turn is over.

  park.py [--answered] {pr <owner/repo>#<n> | ticket <KEY>-<n> | until <YYYY-MM-DDTHH:MM, local> | file <path>}... [since <UTC time>Z]
  park.py [--answered] message                      only a message wakes it (one always does, whatever else is named)
  park.py related <session> {pr <...> | ticket <...>}    one more target for a parked session
  park.py tell <session> <text>                     a message for a parked session, where the project has no bridge
  park.py end <session>                             that session is no longer parked: nothing wakes it

Exit: 0 done, 1 cannot, 2 wrong call, 4 something of the owner's is open here: nothing was recorded.
Records are <session id>.json and messages <session id>.messages/*.txt, in parked_folder of the profile or <config>/tmp/coordinator-parked.
watch.py reads both, wakes the session and removes them.
"""
import contextlib
import datetime
import fcntl
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import sweep  # noqa: E402
import turns  # noqa: E402

TARGET = {"pr": re.compile(r"[\w.-]+/[\w.-]+#[0-9]+", re.A), "ticket": re.compile(r"[A-Z][A-Z0-9]*-[0-9]+", re.A)}
SINCE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z", re.A)
UNTIL = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d", re.A)
POLL, LIMIT = 2, 20 * 60  # seconds: how often the end of the turn is looked for, and for how long
HANDED = "it handed off after it parked"
UNWATCHED = 10 * 60  # seconds without a pass of the watcher after which there is none


class Wrong(Exception):
    """A call that does not say what to wait for."""


class Cannot(Exception):
    pass


def folder():
    path = prof.path_of({})
    return prof.records(path, prof.load(path) if prof.exists(path) else prof.DEFAULTS)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.touch(0o600)  # a record holds the values of worker_env
    tmp.write_text(text)
    tmp.replace(path)


def log(line):
    folder().mkdir(parents=True, exist_ok=True)
    with open(folder() / "park.log", "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {line}\n")


def parse(args, now):
    """{targets, until, files, since} from the words of the call."""
    got = {"targets": [], "until": [], "files": [], "since": ""}
    if args == ["message"]:
        args = []
    elif not args:
        raise Wrong("name what wakes it, or 'message'")
    if len(args) % 2:
        raise Wrong("each kind takes one value")
    for kind, value in zip(args[::2], args[1::2]):
        if kind in TARGET and TARGET[kind].fullmatch(value):
            got["targets"].append([kind, value])
        elif kind == "until" and UNTIL.fullmatch(value):
            try:
                at = datetime.datetime.fromisoformat(value).timestamp()
            except ValueError as e:
                raise Wrong(f"until {value}: {e}")
            if at <= now:
                raise Wrong(f"until {value} is already past")
            got["until"].append(value)
        elif kind == "file" and os.path.isabs(value):
            got["files"].append(value)
        elif kind == "since" and SINCE.fullmatch(value) and not got["since"]:
            if (sweep.as_ms(value) or float("inf")) / 1000 > now + 60:
                raise Wrong(f"since {value} is no time, or is still to come: it is the time of the newest thing you read")
            got["since"] = value
        else:
            raise Wrong(f"not understood: {kind} {value}")
    if got["targets"] and not got["since"]:
        raise Wrong("a change or a ticket needs 'since', the time of the newest thing you read on it")
    got["since"] = got["since"] or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    return got


def watched(now):
    try:
        return now - (folder() / "watch.alive").stat().st_mtime <= UNWATCHED
    except OSError:
        return False


def ancestors(pid, procs):
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        yield pid
        pid = procs[pid][0]


def registered(pid, procs):
    """The registry entry of a live session, or None."""
    s = sweep.record(prof.config() / f"sessions/{pid}.json")
    return s if s and pid in procs and procs[pid][1] == " ".join(str(s.get("procStart")).split()) else None


def myself(procs):
    """(pid, registry entry) of the session that runs this."""
    for pid in ancestors(os.getpid(), procs):
        s = registered(pid, procs)
        if s:
            if not s.get("name"):
                raise Cannot("this session has no name, so nobody could wake it")
            return pid, s
    raise Cannot("this does not run inside a registered session")


def transcript_of(s):
    return prof.config() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(s["cwd"])) / f"{s['sessionId']}.jsonl"


def said(s, p):
    path = transcript_of(s)
    if not os.access(path, os.R_OK):
        raise Cannot(f"its transcript cannot be read, so nobody knows what is open here: {path}")
    return sweep.transcript(path, {own: event for event, own in p["event_names"].items()})


def handed_off(path, p, since):
    """Whether the session of that transcript reported HANDOFF from that time on: a successor goes on in its place."""
    general = {own: event for event, own in p["event_names"].items()}
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - sweep.TAILS[1]))
            lines = f.read().split(b"\n")
    except OSError:
        return False
    for line in lines:
        if b'"assistant"' in line:
            try:
                report = sweep.report_of(json.loads(line), general, ("HANDOFF",))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if report and (report["at"] or 0) >= since:
                return True
    return False


def question(t):
    """The NEEDS-OWNER that the owner has not answered, or None."""
    asked = next((r for r in (t["report"], t["before"]) if r and r["event"] == "NEEDS-OWNER"), None)
    return asked if asked and (t["ownerAt"] or 0) < (asked["at"] or 0) else None


def stamp(now):
    at = datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def still_open(s, p, project, targets, answered):
    """What of the owner's is open here, or ''."""
    if p["park_check"] and targets:
        try:
            r = subprocess.run([*p["park_check"], *(w for t in targets for w in t)], capture_output=True, text=True, timeout=60, cwd=project)
            code, text = r.returncode, (r.stdout or r.stderr).strip()
        except (OSError, subprocess.SubprocessError) as e:
            code, text = -1, str(e)
        if code == 4:
            return f"the owner has a pending step on your targets:\n{text}"
        if code:
            note = f"the park_check of the profile failed ({text[-200:]}): the owner's pending steps were not looked at"
            print(f"park: {note}", file=sys.stderr)
            log(f"{s['name']}: {note}")
    asked = question(said(s, p))
    if asked and not answered:
        return (f"you reported NEEDS-OWNER and the owner has not written here since: {asked['body']}\nWait with the session up. If it was "
                "settled in another place, or it is a text that the coordinator shows, park again with --answered")
    return ""


def make_record(s, procs, pid, p, got, now):
    slot = next((m[1] for a in ancestors(pid, procs) if (m := sweep.ABDUCO.match(procs[a][3]))), "")
    settings = os.environ.get(prof.SETTINGS, "")  # not from ps: there the words of the prompt look like options
    if settings and not (os.path.isabs(settings) and os.path.isfile(settings)):
        raise Cannot(f"the settings file this session was opened with is not there, so it would wake without it: {settings}")
    keep = {"PATH", "CLAUDE_CONFIG_DIR", p["worker_marker"], prof.PROJECT, *p["worker_env"], *([prof.SETTINGS] if settings else [])}
    return {"name": s["name"], "sessionId": s["sessionId"], "cwd": s["cwd"], "slot": slot,
            # No model: a plain resume keeps the last one of the conversation, unless worker_env carries ANTHROPIC_MODEL.
            "flags": ["--settings", settings] if settings else [],
            "env": {k: os.environ[k] for k in sorted(keep) if os.environ.get(k)}, **got,
            "parkedAt": stamp(now)}


def start_leaving(pid, parked_at):
    """The rest runs apart from this turn, which has to end first."""
    subprocess.Popen([sys.executable, "-I", str(HERE / "park.py"), "leave", str(pid), parked_at], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def park(args, now):
    answered = "--answered" in args
    got = parse([a for a in args if a != "--answered"], now)
    ok, procs = turns.processes(sweep.run_utc)
    if not ok:
        raise Cannot("ps failed")
    pid, s = myself(procs)
    path = prof.path_of({"cwd": s["cwd"]})
    if not prof.exists(path):
        raise Cannot(f"no profile at {path}, so nobody would know how to wake it")
    p = prof.load(path)
    if prof.kind(p, s["name"]) == "coordinator":
        raise Cannot("this is the coordinator: it does not park, the others report to it")
    readable(p, got["targets"])
    os.environ["CLAUDE_PROJECT_DIR"] = str(path.parents[2])
    reason = still_open(s, p, path.parents[2], got["targets"], answered)
    if reason:
        print(f"park: not parked, {reason}", file=sys.stderr)
        return 4
    r = {**make_record(s, procs, pid, p, got, now), "project": str(path.parents[2])}
    write(folder() / f"{s['sessionId']}.json", json.dumps(r, indent=1))
    start_leaving(pid, r["parkedAt"])
    print(f"parked: {s['name']} waits on {', '.join(sweep.waits_on(r))}, since {r['since']}. Its process ends with this turn")
    if not watched(now):
        print(f"park: no watcher has passed in {folder()} lately, so nothing will wake it until one runs (scripts/job.py install)")
    return 0


def keep_result(f, s, parked_at):
    """What a turn that the owner did not begin wrote at length goes in the record, for its window is about to close."""
    try:
        found = sweep.unseen_result(transcript_of(s))
        r = sweep.record(f)  # after the long read, just before the write: a newer park has its own helper
        if r and found and r.get("parkedAt") == parked_at and r.get("lastText") != found[0]:
            write(f, json.dumps({**r, "lastText": found[0], "lastTextAt": found[1]}, indent=1))
    except Exception as e:  # it never stops the park
        log(f"{s['name']}: its last text was not kept: {type(e).__name__}: {e}")


def unread(f):
    left = len(list(f.with_suffix(".messages").glob("*.txt")))
    return f"; {left} message{'s' * (left > 1)} left unread in {f.with_suffix('.messages')}" if left else ""


def leave(pid, parked_at):
    """Ends the session of that pid once its turn is over. A session that does not end, or where something of the owner's came up
    meanwhile, is not parked: its record goes away. A record of a later park belongs to the helper of that one."""
    f = s = None
    end, why = time.monotonic() + LIMIT, "its process was not found"

    def mine():
        return f is None or (sweep.record(f) or {}).get("parkedAt") == parked_at

    while time.monotonic() < end and mine():
        time.sleep(POLL)
        ok, procs = turns.processes(sweep.run_utc)
        if not ok:
            continue
        now = registered(pid, procs)
        if not s:
            if not now:
                break
            s, f = now, folder() / f"{now['sessionId']}.json"
            path = prof.path_of({"cwd": s["cwd"]})
            p = prof.load(path)
            why = "its turn did not end"
            continue
        if not now:
            if handed_off(transcript_of(s), p, sweep.as_ms(parked_at)):
                why = HANDED
                break
            log(f"{s['name']}: parked, its process ended")
            return
        if now["sessionId"] != s["sessionId"]:
            why = "its process runs another session now"
            break
        if now.get("status") != "idle" or not mine():
            continue
        try:
            t = said(now, p)
        except Cannot:
            why = "its transcript cannot be read"
            continue
        since = sweep.as_ms(parked_at)
        if (t["ownerAt"] or 0) >= since:
            why = "the owner wrote there after it parked"
            break
        asked = question(t)
        if asked and asked["at"] >= since:
            why = "it asked the owner something after it parked"
            break
        if handed_off(transcript_of(now), p, since):
            why = HANDED
            break
        keep_result(f, now, parked_at)
        # In a terminal that the profile leaves out no window command touches anything: only the process ends.
        if p["window_commands"] and not sweep.left_out({"terminals": sweep.window_of(pid, procs)[2]}, p):
            r = subprocess.run([sys.executable, "-I", str(HERE / "window.py"), "close", "--keep", s["name"]], capture_output=True, text=True)
            why = f"the close was refused: {r.stderr.strip()[-300:]}"
            if r.returncode:
                time.sleep(POLL * 10)
        else:
            os.kill(pid, signal.SIGTERM)
            why = "it did not end when asked to"
            time.sleep(POLL * 2)
    if f and mine():
        f.unlink(missing_ok=True)
        log(f"{s['name']}: not parked, {why}{unread(f)}")
    elif not f:
        log(f"pid {pid}: {why}, its record of {parked_at} stays")


def parked(name):
    """(file, record) of the parked session with exactly that name."""
    def named(pattern):
        return [(f, r) for f in sorted(folder().glob(pattern)) if (r := sweep.record(f)) and r.get("name") == name]

    records = named("*.json")
    found = records or named("*.waking")  # the claim of a wake under way; a newer park wins over it
    if len(found) != 1:
        raise Cannot(f"{len(found) or 'no'} parked sessions are called {name!r}")
    ok, procs = turns.processes(sweep.run_utc)
    if not ok:
        raise Cannot("ps failed, so nobody knows whether it is still up")
    for f in (prof.config() / "sessions").glob("*.json"):
        s = registered(int(f.stem), procs) if f.stem.isdigit() else None
        if s and s.get("sessionId") == found[0][1].get("sessionId"):
            raise Cannot(f"{name!r} is still up: use SendMessage")
    if not records:
        raise Cannot(f"{name!r} is being woken and has not taken a turn yet: try again later")
    return found[0]


def readable(p, targets):
    if not p["ticket_command"] and any(kind == "ticket" for kind, _ in targets):
        raise Cannot("the profile names no 'ticket_command', so nobody would see a change of that ticket: wait on something else")


def related(name, kind, value):
    if kind not in TARGET or not TARGET[kind].fullmatch(value):
        raise Wrong(f"not understood: {kind} {value}")
    path = prof.path_of({})
    readable(prof.load(path) if prof.exists(path) else prof.DEFAULTS, [[kind, value]])
    f, r = parked(name)
    if [kind, value] not in r["targets"]:
        now = sweep.record(f)  # read again: the watcher may have claimed it since
        if not now or now.get("parkedAt") != r.get("parkedAt"):
            raise Cannot(f"the record of {name!r} changed meanwhile: try again")
        now["targets"].append([kind, value])
        write(f, json.dumps(now, indent=1))
    print(f"{name} also waits on {kind} {value}")


def tell(name, text):
    path = prof.path_of({})
    if prof.exists(path) and prof.load(path)["bridge_client"]:
        raise Cannot("this project has a bridge: send the message through it")
    if not text.strip():
        raise Wrong("the message is empty")
    f, r = parked(name)
    write(f.with_suffix(".messages") / f"{time.time_ns()}.txt", text)
    print(f"left for {name}: it wakes with it when the watcher passes")


def by_hand(r, command):
    """The line that resumes the session of a record in a terminal."""
    own = [f"{k}={v}" for k, v in r["env"].items() if k == "CLAUDE_CONFIG_DIR"]
    return f"cd {shlex.quote(r['cwd'])} && {shlex.join([*(['env', *own] if own else []), *command, '--resume', r['sessionId'], *r['flags']])}"


@contextlib.contextmanager
def between_passes():
    """While no pass of the watcher is at work: one would write a record back that it is about to wake."""
    try:
        f = open(folder() / "watch.flock", "a" if (folder() / "watch.flock").exists() else "r")
    except FileNotFoundError:  # no watcher ever worked here, and the file would say that one did
        yield
        return
    with f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def end(name):
    path = prof.path_of({})
    command = (prof.load(path) if prof.exists(path) else prof.DEFAULTS)["claude_command"]
    with between_passes():
        f, r = parked(name)
        f.unlink()
    log(f"{name}: no longer parked, ended by name{unread(f)}")
    try:
        stays = f". Its conversation stays: {by_hand(r, command)}"
    except (KeyError, TypeError, AttributeError):  # a damaged record is ended too
        stays = ""
    print(f"{name} is no longer parked{unread(f)}{stays}")


def main(args, now=None):
    try:
        if args[:1] == ["leave"]:
            leave(int(args[1]), args[2])
        elif args[:1] == ["related"] and len(args) == 4:
            related(*args[1:])
        elif args[:1] == ["tell"] and len(args) == 3:
            tell(*args[1:])
        elif args[:1] == ["end"] and len(args) == 2:
            end(args[1])
        else:
            return park(args, now or time.time())
        return 0
    except Wrong as e:
        print(f"park: {e}\n{__doc__.split('Exit:')[0].split(chr(10), 2)[2].rstrip()}", file=sys.stderr)
        return 2
    except (Cannot, prof.ProfileError) as e:
        print(f"park: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
