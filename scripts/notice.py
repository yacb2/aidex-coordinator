#!/usr/bin/env python3
"""notice.py '{"<session>": "<status>"}' ['["<id>"]']: what reaches nobody unless the coordinator acts: bridge messages that a session left unread,
parked sessions that do not wake, or that no watcher looks at, and live ones stopped at a permission prompt, which cannot speak: of those only the ones
whose session id is in the list. The names are those the pane knows; the ones of the last days are kept here, for a coordinator that starts
with an empty pane.
notice.py --told '["<key>"]': these were said to the coordinator, so they are not new again.

Prints {"items": [{"key", "text", "say"}], "new": [keys], "error": why something could not be read, or null}. A message to a parked session is
its watcher's, and one that is younger than WAIT may still be on its way. `text` is for the pane. `say` is for a turn of the coordinator: it
has no word of the message nor of an error, which somebody else wrote and a turn could take for an order.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), "hooks"), HERE]
import coordinator_profile as prof  # noqa: E402
import events  # noqa: E402
import park  # noqa: E402
import sweep  # noqa: E402
import turns  # noqa: E402
import watch  # noqa: E402

WAIT, WAIT_BUSY = 3 * 60, 15 * 60  # seconds that a message has to arrive by itself; a session at work reads it at its next step or later
AWAKE, LOOKS = 5 * 60, 4 * 60  # seconds that a late watcher has to end a pass, for the computer may have slept; and between two looks of a computer that did not
STOPPED, PROMPTS = 10 * 60, ("permission prompt", "sandbox request")  # seconds at one of these; a question is reported by who asks it
WAKES = 3  # failed wakes of a session after which somebody has to look
DAYS, NAMES, TOLD = 14, 80, 1000  # how long a name that was seen is asked for, how many of them, and how many keys are kept
LEFT_OUT = "left out"  # the status of a session that the profile leaves out of the pane
SHOWN = 5  # names in one item
LIMIT, NOT_KNOWN = 60, 2  # seconds for the call of the bridge; its exit code for a verb that it does not have


@contextlib.contextmanager
def kept_file(path):
    """(the keys that were told, {name: when it was last seen}, {what is wrong: when it was first and last seen}), to change in place.
    Alone: two coordinators run during a handoff."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = sweep.record(path) or {}
        told = old["told"] if isinstance(old.get("told"), list) else []
        names = old["names"] if isinstance(old.get("names"), dict) else {}
        seen = old["seen"] if isinstance(old.get("seen"), dict) else {}
        before = json.dumps([told, names, seen])
        yield told, names, seen
        if json.dumps([told, names, seen]) != before:
            park.write(path, json.dumps({"told": told, "names": names, "seen": seen}))


def quoted(name):
    """A name that others chose, which cannot close its own quotes."""
    return json.dumps(events.clean(name, 120), ensure_ascii=False)


def unread(client, project, sessions, now):
    """(items, why they could not be read). One call for all the sessions: this runs every two minutes. A client without it says nothing."""
    names = [n for n, status in sessions.items() if status not in ("parked", "waking")]
    if not names:
        return [], None
    items = []
    try:
        r = subprocess.run([client, "unread", *names], cwd=project, capture_output=True, text=True, errors="replace", timeout=LIMIT)
        if r.returncode == NOT_KNOWN:
            return [], None
        if r.returncode:
            raise ValueError(sweep.clip(r.stderr) or f"exit {r.returncode}")
        for name, messages in json.loads(r.stdout)["unread"].items():
            status = sessions[name]
            wait = WAIT_BUSY if status in ("busy", "this session", "not listed") else WAIT
            for number, sender, text, at in [(int(m["id"]), str(m["from"]), str(m["text"]), sweep.as_ms(m["at"])) for m in messages]:
                if at is not None and at <= (now - wait) * 1000:
                    head, tail = f"message {number}", f"({events.clean(status, 20)}), unread for {sweep.ago(at, now).removesuffix(' ago')}"
                    items.append({"key": head, "text": f"{head} from {events.clean(sender)} to {events.clean(name)} {tail}: \"{events.clean(text, 160)}\"",
                                  "say": f"{head} from {quoted(sender)} to {quoted(name)} {tail}"})
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as e:
        return [], f"the bridge: {events.clean(e)}"
    return items, None


def asleep(folder, seen, now):
    """Parked sessions that did not wake or may not. Those that one cause keeps from waking are one item, for as long as there is one."""
    items, held = [], {}
    for f in sorted(folder.glob("*.json")):
        r = sweep.record(f)
        if r is None:
            with contextlib.suppress(OSError):  # it was claimed, or woke, since the list was made
                items.append({"key": f"unreadable {f.stem} {f.stat().st_mtime_ns}", "text": f"the park record {events.clean(f.name)} cannot be read, so that session does not wake",
                              "say": f"the park record {quoted(f.name)} cannot be read, so that session does not wake"})
            continue
        name, error = r["name"] if isinstance(r.get("name"), str) else f.name, events.clean(r.get("error") or "no reason kept")
        tries, stuck = r["wakes"] if isinstance(r.get("wakes"), int) else 0, r.get("stuck")
        if tries >= WAKES:
            items.append({"key": f"wake {f.stem} {r.get('parkedAt')}", "text": f"{events.clean(name)} did not wake in {tries} tries: {error}",
                          "say": f"{quoted(name)} did not wake in {tries} tries; watch.log and the sweep say why"})
        elif isinstance(stuck, dict) and isinstance(stuck.get("passes"), int) and stuck["passes"] >= watch.STREAK:
            held.setdefault(f"stuck {stuck.get('cause')}", []).append((name, error))
    for key in [k for k in seen if k.startswith("stuck ") and k not in held]:
        del seen[key]
    for cause, of in held.items():
        since = seen.setdefault(cause, now)
        names, more = [n for n, _ in of[:SHOWN]], f" and {len(of) - SHOWN} more" if len(of) > SHOWN else ""
        items.append({"key": f"{cause} {since}",
                      "text": f"{', '.join(map(events.clean, names))}{more} may not wake: {of[0][1]}",
                      "say": f"{', '.join(map(quoted, names))}{more} may not wake; watch.log and the sweep say why"})
    return items


def stopped(ids, now):
    """Live sessions that wait at a permission prompt: no turn of theirs runs, so none of them can report it. By id: another session, of
    another project or left out by the profile, may have the same name."""
    def waits(s):
        since = s.get("statusUpdatedAt")
        return (s.get("status") == "waiting" and s.get("waitingFor") in PROMPTS and isinstance(s.get("name"), str)
                and s.get("sessionId") in ids and type(since) is int and 0 < since <= (now - STOPPED) * 1000)

    files = [f for f in sorted((prof.config() / "sessions").glob("*.json")) if f.stem.isdigit() and waits(sweep.record(f) or {})]
    items, (ok, procs) = [], turns.processes(sweep.run_utc) if files else (False, {})
    for s in filter(None, (park.registered(int(f.stem), procs) for f in files)) if ok else []:
        if waits(s):  # read again: it may have gone on since
            what = f"has been stopped at a {s['waitingFor']} for {sweep.ago(s['statusUpdatedAt'], now).removesuffix(' ago')}: only a person can answer it, in its window"
            items.append({"key": f"prompt {s.get('sessionId')} {s['statusUpdatedAt']}", "text": f"{events.clean(s['name'])} {what}", "say": f"{quoted(s['name'])} {what}"})
    return items


def unwatched(folder, seen, now):
    """That the watcher of the parked sessions ends no pass, while there are any."""
    try:
        passed = int((folder / "watch.alive").stat().st_mtime)
    except OSError:
        passed = 0
    parked, key = len(list(folder.glob("*.json"))), f"watcher {passed}"
    old = seen.get(key)
    for k in [k for k in seen if k.startswith("watcher ")]:
        del seen[k]
    if not parked or now - passed <= park.UNWATCHED:
        return []
    first, last = old if isinstance(old, list) and len(old) == 2 and all(isinstance(n, (int, float)) for n in old) else (now, now)
    if not 0 <= now - last <= LOOKS:
        first = now
    seen[key] = [first, now]
    if now - first < AWAKE:
        return []
    what = f"ended no pass for {sweep.ago(passed * 1000, now).removesuffix(' ago')}" if passed else "never ended a pass"
    text = f"the watcher {what}, so no parked session wakes ({parked} parked)"
    return [{"key": key, "text": text, "say": text}]


def main(args):
    is_told = args[:1] == ["--told"]
    try:
        given = json.loads(args[is_told])
        ids = json.loads(args[1]) if len(args) == 2 and not is_told else []
        if len(args) > 2 or not isinstance(given, list if is_told else dict) or not isinstance(ids, list):
            raise ValueError
    except (IndexError, ValueError):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        path = prof.path_of({})
        p = prof.load(path)
        kept = prof.config() / f"tmp/coordinator-told-{hashlib.sha1(str(path).encode()).hexdigest()[:12]}.json"
        now = time.time()
        with kept_file(kept) as (told, names, seen):
            if is_told:  # never forgotten for being away for a while: a key is of one message, or of one park
                told[:] = [*told, *(k for k in given if k not in told)][-TOLD:]
                return 0
            for n in [n for n, status in given.items() if status == LEFT_OUT]:
                del given[n]
                names.pop(n, None)
            for n, status in given.items():
                at = names.get(n)
                if not isinstance(at, (int, float)) or (status != "closed" and now - at > 3600):  # not a write for every look
                    names[n] = now
            left = sorted((x for x in names.items() if isinstance(x[1], (int, float)) and now - x[1] < DAYS * 86400), key=lambda x: x[1])[-NAMES:]
            names.clear()
            names.update(left)
            folder = prof.records(path, p)
            items = [*unwatched(folder, seen, now), *asleep(folder, seen, now)]
        items += stopped(ids, now)
        error = None
        if p["bridge_client"]:
            more, error = unread(prof.folder(path, p["bridge_client"]), path.parents[2], {n: given.get(n, "not listed") for n in names}, now)
            items += more
        keys = [i["key"] for i in items]
    except (prof.ProfileError, OSError) as e:
        print(f"notice: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"items": items, "new": [k for k in keys if k not in told], "error": error}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
