#!/usr/bin/env python3
"""window.py show <name>: brings the window of a session to the front; one with no window gets it, a parked one is woken first.
window.py open|attach|detach|close [--keep] [arguments of that command]: runs the profile's window command and, where the
tiler is installed, tiles the windows after it. close refuses a session that still holds a port, a container or a simulator
(--keep: it stays up on purpose), and close and detach refuse one that is not idle, before the command looks at anything.
"""
import fcntl
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import sweep  # noqa: E402

VERBS = ("open", "attach", "detach", "close")
WAIT = 5  # seconds: the tiler sees a new or closed window a moment after the command returns
WAKING, PAUSE = 60, 2  # seconds that a woken session has to come up, and between two looks at it
TILER_LIMIT = 10  # seconds for each call of the tiler: one that waits for a permission of the system never answers


def look(script, *args):
    """The JSON that a script of this plugin prints, or None."""
    try:
        r = subprocess.run([sys.executable, "-I", str(HERE / script), "--json", *args], capture_output=True, text=True, timeout=120)
        return json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def names(holder, name):
    """Whether the holder text of turns.py names this very session: 'AC-1' is neither 'AC-1 form' nor 'AC-1 (2)'."""
    return bool(re.search(rf"(?:^|, |: | / |held by ){re.escape(name)}(?:$|[,;)]| / | \(by folder)", holder))


def why_not(verb, name, keep):
    """Why the session cannot be closed or detached now, or ''."""
    swept = look("sweep.py", name)
    if swept is None:
        return "the sweep failed, so its status is unknown"
    found = swept["sessions"]
    if len(found) != 1:
        return f"{len(found)} sessions have exactly that name"
    if sweep.left_out(found[0], prof.load(prof.path_of({}))):
        return f"the owner works with it in {found[0]['window']}, which the profile leaves out"
    status = found[0]["status"]
    if status == "parked":
        return "it is parked: it has no process and no window"
    if status not in (("idle", "shell") if verb == "detach" else ("idle",)):
        return f"its status is {status}, not idle" + (": a command of it runs in the background" if status == "shell" else "")
    return "" if keep or verb == "detach" else held_by(name, found[0]["cwd"])


def held_by(name, cwd):
    """What stops a close because the session holds it, or ''. What nobody could be told to hold is only said: a session often
    works in a folder that has the servers of others below it."""
    def say(text):
        print(f"window: {text}", file=sys.stderr)

    p = prof.load(prof.path_of({}))
    if not p["ports"] and not any(p["project_roots"]):
        say("not looked at for what it holds: the profile names no ports or project_roots")
        return ""
    turns = look("turns.py")
    if turns is None or {"claude agents", "ps"} & set(turns["unavailable"]):
        return "what it holds is unknown, the look at the turns failed. Try again, or pass --keep"
    if turns["unavailable"]:
        say(f"not looked at for what it holds: {', '.join(turns['unavailable'])}")
    held = [r["resource"] for r in turns["rows"] if names(r["holder"], name)]
    if held:
        return f"it holds {'; '.join(held)}. Have it stop them first, or pass --keep if they must stay up"
    folder = os.path.realpath(cwd)
    maybe = [r["resource"] for r in turns["rows"] if r["orphan"] or r["holder"].startswith("unknown")
             if not r["cwd"] or os.path.join(os.path.realpath(r["cwd"]), "").startswith(os.path.join(folder, ""))]
    if maybe:
        say(f"holder unknown, maybe its own: {'; '.join(maybe)}")
    return ""


def tiler(*args, **more):
    """What a call of the tiler gave, or None when it did not come back in time."""
    try:
        return subprocess.run(["tatami", *args], timeout=TILER_LIMIT, **more)
    except (OSError, subprocess.SubprocessError):
        return None


def windows(space):
    """The windows of that space, or None."""
    r = tiler("windows", capture_output=True, text=True)
    if r is None:
        return None
    rows = [line.split("\t") for line in r.stdout.splitlines()]
    return {f[2] for f in rows if len(f) > 5 and f[5] == space}


def lock_of(name):
    return prof.config() / f"tmp/coordinator-show-{hashlib.sha1(name.encode()).hexdigest()[:12]}.lock"


def asked_for(name):
    """When the owner last asked to see that session, or 0."""
    try:
        return lock_of(name).stat().st_mtime
    except OSError:
        return 0


def show(name, folder):
    """The exit code. A second press while the first is at work does nothing: both would open a window."""
    lock = lock_of(name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as f:
        os.utime(lock)
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return bring(name, folder)


def bring(name, folder):
    """The exit code; why it could not, on stderr."""
    def one():
        found = (look("sweep.py", name) or {}).get("sessions")
        return found[0] if found and len(found) == 1 else found

    def no(why):
        print(f"window: {name!r}: {why}", file=sys.stderr)
        return 1

    s = one()
    if s is None:
        return no("the sweep failed, so nobody knows where it is")
    if not isinstance(s, dict):
        return no(f"{len(s)} sessions have exactly that name")
    if s["status"] == "parked":
        code = subprocess.run([sys.executable, "-I", str(HERE / "watch.py"), "wake", name]).returncode
        s = one()
        if code and (not isinstance(s, dict) or s["status"] == "parked"):  # else the watcher was waking it at that moment
            return code
    end = time.monotonic() + WAKING
    while not isinstance(s, dict) or s["status"] in ("parked", "waking"):
        if time.monotonic() >= end:
            return no(f"it was woken and is not up after {WAKING} s")
        time.sleep(PAUSE)
        s = one()
    if s["window"] == "none":
        return main(["attach", name], is_asked=True)
    focus = os.path.join(folder, "focus.sh")
    if not os.path.isfile(focus):
        return no(f"it has a window already ({s['window']}), and window_commands has no focus.sh to bring it to the front")
    return subprocess.run(["bash", focus, name]).returncode


def main(args, is_asked=False):
    """is_asked: the owner asked to see it now, so the new window may take the keyboard."""
    verb = args[0] if args else ""
    if verb == "show" and (len(args) != 2 or args[1].startswith("-")):
        verb = ""
    if verb not in (*VERBS, "show"):
        print("usage: window.py show <name>, or window.py open|attach|detach|close [--keep] [arguments of that command]", file=sys.stderr)
        return 2
    keep, rest = "--keep" in args, [a for a in args[1:] if a != "--keep"]
    path = prof.path_of({})
    try:
        p = prof.load(path)
    except prof.ProfileError as e:
        print(f"window: {e}", file=sys.stderr)
        return 1
    if not p["window_commands"]:
        print("window: the profile names no 'window_commands': ask the owner to do it by hand", file=sys.stderr)
        return 1
    folder = prof.folder(path, p["window_commands"])
    if verb == "show":
        return show(args[1], folder)
    command = os.path.join(folder, verb + ".sh")
    if verb in ("close", "detach"):
        # Only the session that is checked here may reach the command, and nothing that turns its own checks off.
        if len([a for a in rest if a != "--dry-run"]) != 1 or rest[-1].startswith("-"):
            print(f"window: {verb} takes [--dry-run] and the name of one session", file=sys.stderr)
            return 2
        reason = why_not(verb, rest[-1], keep)
        if reason:
            print(f"refused: '{rest[-1]}': {reason}", file=sys.stderr)
            return 1
    space = p["tiler_space"] if shutil.which("tatami") else ""
    if not space:
        return subprocess.run(["bash", command, *rest]).returncode
    before = windows(space)
    if before is not None and verb in ("open", "attach") and not is_asked:  # the new window does not take the keyboard from the owner
        tiler("hold", "8", capture_output=True)
    code = subprocess.run(["bash", command, *rest]).returncode
    end, after = time.monotonic() + WAIT, None if before is None else windows(space)
    while code == 0 and after == before and after is not None and time.monotonic() < end:
        time.sleep(0.25)
        after = windows(space)
    tiled = None if before is None or after is None else tiler("tile", space, *sorted(after - before))
    if tiled is None or tiled.returncode:
        print("window: the tiler failed; the window command itself was not affected", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
