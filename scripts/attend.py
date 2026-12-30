#!/usr/bin/env python3
"""attend.py '<JSON list>' ['<JSON list>']: gives a window to each live session that asks for the owner and has none. The pane of the coordinator calls it
after each look at the sessions, with what is open: [{"id", "name", "question", "dialog", "where"}]: ms of its newest question and of the
dialog that is up, 0 for none, and where it shows: "window", "none" or "parked".

One window for each ask: it keeps, by session, the newest question and dialog that had one, so a window that the owner closed comes back
only when that session asks again. A park that took a window away makes it forget what the session had: the owner did not close that one.
Behind a locked screen nothing is opened and nothing is kept, so it opens after the unlock. An ask whose window did not come is not served:
it is tried again, each time later, and one whose window command ended well only after a good while, or two could open.

The second list has the sessions that reported and hold nothing of the owner's: [{"id", "name", "at"}], `at` when it last
changed. One of them loses its window, and goes on without it, only when that window is the very one that was opened here, nothing changed
there since, its prompt box is known to be empty, and the owner did not ask to see it. Nothing goes while the owner is at the keyboard or the mouse: it may be on the screen.
Prints JSON: opened, taken, failed, locked.
Exit: 0 done, 1 cannot, 2 wrong call.
"""
import fcntl
import hashlib
import json
import pathlib
import plistlib
import re
import subprocess
import sys
import time
from xml.parsers.expat import ExpatError

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import sweep  # noqa: E402
import window  # noqa: E402

RETRY, RETRY_MOST = 60, 600  # seconds until an ask whose window did not come is tried again, doubling up to the second
SLOW = 30  # seconds: a window command that fails after that long found a terminal that does not answer, and may have left it a request
TOLD = 180  # seconds that what a session said of its prompt box holds: it says it each minute
AWAY = 600  # seconds with no key and no move of the mouse after which nobody reads what is on the screen
KINDS = ("question", "dialog")
LIMIT = 180  # seconds for one window: above the 120 that a request to a terminal that hangs may wait, or a second one would be queued

clock = time.time


def is_locked():
    """Whether the screen is locked. When nobody can tell it counts as open: a window too many is better than an ask that nobody sees."""
    try:
        r = subprocess.run(["ioreg", "-n", "Root", "-d1", "-a"], capture_output=True, timeout=10)
        users = plistlib.loads(r.stdout).get("IOConsoleUsers") or []
        return any(u.get("CGSSessionScreenIsLocked") for u in users if u.get("kCGSSessionOnConsoleKey"))
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, plistlib.InvalidFileException, ExpatError):
        return False


def is_away():
    """Whether nobody touched the keyboard or the mouse for a good while: a window may be read with another one in front. Untold, no."""
    try:
        r = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-r", "-k", "HIDIdleTime", "-d", "1"], capture_output=True, text=True, timeout=10)
        return int(re.search(r'"HIDIdleTime" = (\d+)', r.stdout)[1]) / 1e9 >= AWAY
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return False


def is_box_empty(session):
    """Whether the session itself said a moment ago that no text waits in its prompt box. Untold, no."""
    try:
        file = prof.config() / "tmp/coordinator-drafts" / session
        return 0 <= clock() - file.stat().st_mtime <= TOLD and file.read_text() == "empty"
    except (OSError, ValueError):
        return False


def free_of(text):
    given = json.loads(text)
    if not (isinstance(given, list) and all(isinstance(a, dict) and all(isinstance(a.get(k), str) and a[k] for k in ("id", "name"))
                                            and type(a.get("at")) in (int, float) for a in given)):
        raise ValueError("not a list of sessions")
    return given


def asks_of(text):
    given = json.loads(text)
    if not (isinstance(given, list) and all(
            isinstance(a, dict) and all(isinstance(a.get(k), str) and a[k] for k in ("id", "name"))
            and all(type(a.get(k)) in (int, float) for k in KINDS) and a.get("where") in ("window", "none", "parked") for a in given)):
        raise ValueError("not a list of asks")
    return given


def attach(name):
    """('' or why the window did not come, what to do then: "soon" for another try, "late", or "stop": late, and the ones after it too; with a
    window, the processes that show it)."""
    began = clock()
    try:
        r = subprocess.run([sys.executable, "-I", str(HERE / "window.py"), "attach", name], capture_output=True, text=True, timeout=LIMIT)
    except subprocess.TimeoutExpired:
        return f"the window command did not end in {LIMIT} s", "stop"
    except OSError as e:
        return str(e)[:200], "soon"
    if r.returncode:
        return (r.stdout + r.stderr).strip().split("\n")[-1][:200] or f"exit {r.returncode}", "stop" if clock() - began >= SLOW else "soon"
    seen = window.look("sweep.py", name)
    if seen is None:
        return "nobody could tell whether its window came", "late"
    if any(s["name"] == name and s["window"] == "none" for s in seen["sessions"]):
        return "the window command ended well, but no window shows the session", "late"
    return "", next((s.get("clients") for s in seen["sessions"] if s["name"] == name), None)


def main(args):
    try:
        asks, free = asks_of(args[0]), free_of(args[1]) if len(args) > 1 else []
        if len(args) > 2:
            raise ValueError("too many arguments")
    except (IndexError, TypeError, ValueError) as e:
        print(f"attend: {e}", file=sys.stderr)
        return 2
    try:
        path = prof.path_of({})
        if not prof.load(path)["window_commands"]:
            print(json.dumps({"opened": [], "taken": [], "failed": {}, "locked": False}))
            return 0
        key = hashlib.sha1(str(path).encode()).hexdigest()[:12]
        kept = prof.config() / f"tmp/coordinator-attended-{key}.json"
        kept.parent.mkdir(parents=True, exist_ok=True)
        with open(kept.with_suffix(".lock"), "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:  # another coordinator, in the middle of a handoff
                print(json.dumps({"opened": [], "taken": [], "failed": {}, "locked": False}))
                return 0
            out = serve(asks, free, kept)
    except (prof.ProfileError, OSError) as e:
        print(f"attend: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out))
    return 0


def serve(asks, free, kept):
    state = {k: v for k, v in (sweep.record(kept) or {}).items() if isinstance(v, dict)}
    out, said = {"opened": [], "taken": [], "failed": {}, "locked": False}, json.dumps(state)

    def save():
        nonlocal said
        if (now := json.dumps(state)) != said:
            tmp = kept.with_suffix(".tmp")
            tmp.write_text(now)
            tmp.replace(kept)
            said = now

    def had(ask, where):
        seen = state.get(ask["id"], {})
        state[ask["id"]] = {**{k: max(ask[k], seen.get(k, 0)) for k in KINDS}, "where": where, **({"ours": seen["ours"]} if "ours" in seen else {})}

    for ask in asks:
        if ask["where"] == "window":
            had(ask, "window")
        elif ask["id"] in state:
            if ask["where"] == "none":
                state[ask["id"]]["where"] = "none"
            elif state[ask["id"]].get("where") == "window":
                del state[ask["id"]]
    save()

    def is_newer(ask, times):
        return any(ask[k] > times.get(k, 0) for k in KINDS)

    def is_due(ask):
        seen = state.get(ask["id"], {})
        ahead = seen.get("retry", 0) - clock()  # more than the longest wait: the clock was set back
        return is_newer(ask, seen) and (is_newer(ask, seen.get("tried", {})) or not 0 < ahead <= RETRY_MOST)

    want = [a for a in asks if a["where"] == "none" and is_due(a)]
    for ask in sorted(want, key=lambda a: max(a[k] for k in KINDS)):
        if is_locked():  # looked at each time: it may be locked while the window before opens
            out["locked"] = True
            break
        # Kept before the attach, which may be cut: the terminal may hold its request all the same.
        seen = state.setdefault(ask["id"], {})
        last = seen.get("tried", {})
        seen.update(tries=1 if is_newer(ask, last) else seen.get("tries", 0) + 1, tried={k: max(ask[k], last.get(k, 0)) for k in KINDS},
                    retry=clock() + RETRY_MOST)
        save()
        began = clock()  # a press while it opens is of the owner too
        why, then = attach(ask["name"])
        if why:  # not served: a terminal that does not answer for a while must not cost the window
            out["failed"][ask["name"]] = why
            wait = min(RETRY * 2 ** min(seen["tries"] - 1, 10), RETRY_MOST) if then == "soon" else RETRY_MOST
            seen["retry"] = clock() + wait
        else:
            out["opened"].append(ask["name"])
            had(ask, "window")
            state[ask["id"]].pop("ours", None)
            if then:
                state[ask["id"]]["ours"] = {"at": began, "clients": then}
        save()
        if why and then == "stop":
            return out

    for s in free:
        seen = state.get(s["id"], {})
        ours = seen.get("ours")
        if not ours or 0 < ours.get("retry", 0) - clock() <= RETRY_MOST:
            continue
        found = (window.look("sweep.py", s["name"]) or {}).get("sessions")
        if found is None:
            continue
        if window.asked_for(s["name"]) >= ours["at"] or len(found) != 1 or found[0].get("clients") != ours["clients"]:
            del seen["ours"]  # the owner wants it, or closed it and this is another one
        elif found[0]["updatedAt"] == s["at"] and found[0]["status"] == "idle" and is_box_empty(s["id"]) and is_away() and not is_locked():
            ours["retry"] = clock() + RETRY_MOST
            save()
            try:
                r = subprocess.run([sys.executable, "-I", str(HERE / "window.py"), "detach", s["name"]], capture_output=True, text=True, timeout=LIMIT)
                why = "" if r.returncode == 0 else (r.stdout + r.stderr).strip().split("\n")[-1][:200] or f"exit {r.returncode}"
            except (OSError, subprocess.SubprocessError) as e:
                why = str(e)[:200]
            if why:
                out["failed"][s["name"]] = f"its window was not taken away: {why}"
            else:
                out["taken"].append(s["name"])
                del seen["ours"]
                seen["where"] = "none"
        save()
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
