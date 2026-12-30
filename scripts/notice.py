#!/usr/bin/env python3
"""notice.py '{"<session>": "<status>"}': what reaches nobody unless the coordinator acts: bridge messages that a session left unread, and
parked sessions that do not wake. The names are those the pane knows; the ones of the last days are kept here, for a coordinator that starts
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

WAIT, WAIT_BUSY = 3 * 60, 15 * 60  # seconds that a message has to arrive by itself; a session at work reads it at its next step or later
WAKES = 3  # failed wakes of a session after which somebody has to look
DAYS, NAMES, TOLD = 14, 80, 1000  # how long a name that was seen is asked for, how many of them, and how many keys are kept
LEFT_OUT = "left out"  # the status of a session that the profile leaves out of the pane
LIMIT, NOT_KNOWN = 60, 2  # seconds for the call of the bridge; its exit code for a verb that it does not have


@contextlib.contextmanager
def kept_file(path):
    """(the keys that were told, {name: when it was last seen}), to change in place. Alone: two coordinators run during a handoff."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = sweep.record(path) or {}
        told = old["told"] if isinstance(old.get("told"), list) else []
        names = old["names"] if isinstance(old.get("names"), dict) else {}
        before = json.dumps([told, names])
        yield told, names
        if json.dumps([told, names]) != before:
            park.write(path, json.dumps({"told": told, "names": names}))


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


def asleep(folder):
    items = []
    for f in sorted(folder.glob("*.json")):
        r = sweep.record(f) or {}
        if isinstance(r.get("wakes"), int) and r["wakes"] >= WAKES and isinstance(r.get("name"), str):
            items.append({"key": f"wake {f.stem} {r.get('parkedAt')}",
                          "text": f"{events.clean(r['name'])} did not wake in {r['wakes']} tries: {events.clean(r.get('error') or 'no reason kept')}",
                          "say": f"{quoted(r['name'])} did not wake in {r['wakes']} tries; watch.log and the sweep say why"})
    return items


def main(args):
    is_told = args[:1] == ["--told"]
    try:
        given = json.loads(args[-1])
        if len(args) != 1 + is_told or not isinstance(given, list if is_told else dict):
            raise ValueError
    except (IndexError, ValueError):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        path = prof.path_of({})
        p = prof.load(path)
        kept = prof.config() / f"tmp/coordinator-told-{hashlib.sha1(str(path).encode()).hexdigest()[:12]}.json"
        now = time.time()
        with kept_file(kept) as (told, names):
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
        items, error = asleep(prof.records(path, p)), None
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
