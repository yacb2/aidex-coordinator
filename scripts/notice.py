#!/usr/bin/env python3
"""notice.py '{"<session>": "<status>"}': what reaches nobody unless the coordinator acts: bridge messages that a session left unread, and
parked sessions that do not wake. The names are those the pane knows, closed ones too.
notice.py --told '["<key>"]': these were said to the coordinator, so they are not new again.

Prints {"items": [{"key", "text"}], "new": [keys], "error": why something could not be read, or null}. A message to a parked session is
its watcher's, and one that is younger than WAIT may still be on its way.
"""
import concurrent.futures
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

WAIT = 3 * 60  # seconds that a message has to arrive by itself
WAKES = 3  # failed wakes of a session after which somebody has to look
AT_ONCE, LIMIT = 8, 20  # sessions asked for at the same time; seconds for each call of the bridge


def ask(client, project, name):
    """The unread messages of one session."""
    def call(*args):
        r = subprocess.run([client, *args], cwd=project, capture_output=True, text=True, errors="replace", timeout=LIMIT)
        if r.returncode:
            raise ValueError(sweep.clip(r.stderr) or f"exit {r.returncode}")
        return r.stdout

    found = json.loads(call("read", call("address", name).strip()))["messages"]
    return [(int(m["id"]), str(m["from"]), str(m["text"]), sweep.as_ms(m["at"])) for m in found]


def unread(client, project, sessions, now):
    """(items, why not all could be read)."""
    items, error = [], None
    names = [n for n, status in sessions.items() if status not in ("parked", "waking")]
    with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
        asked = {name: pool.submit(ask, client, project, name) for name in names}
    for name, answer in asked.items():
        try:
            for number, sender, text, at in answer.result():
                if at is not None and at <= (now - WAIT) * 1000:
                    items.append({"key": f"message {number}", "text": f"message {number} from {events.clean(sender)} to {events.clean(name)} "
                                  f"({sessions[name]}), unread for {sweep.ago(at, now).removesuffix(' ago')}: \"{events.clean(text, 160)}\""})
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
            error = f"the bridge: {events.clean(e)}"
    return items, error


def asleep(folder):
    items = []
    for f in sorted(folder.glob("*.json")):
        r = sweep.record(f) or {}
        if isinstance(r.get("wakes"), int) and r["wakes"] >= WAKES and isinstance(r.get("name"), str):
            items.append({"key": f"wake {f.stem} {r.get('parkedAt')}",
                          "text": f"{events.clean(r['name'])} did not wake in {r['wakes']} tries: {events.clean(r.get('error') or 'no reason kept')}"})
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
        told = (sweep.record(kept) or {}).get("told")
        told = told if isinstance(told, list) else []
        if is_told:
            park.write(kept, json.dumps({"told": [*told, *(k for k in given if k not in told)]}))
            return 0
        items, error = asleep(prof.records(path, p)), None
        if p["bridge_client"]:
            more, error = unread(prof.folder(path, p["bridge_client"]), path.parents[2], given, time.time())
            items += more
        keys = [i["key"] for i in items]
        if error is None and (left := [k for k in told if k in keys]) != told:  # what is settled is forgotten
            park.write(kept, json.dumps({"told": left}))
    except (prof.ProfileError, OSError) as e:
        print(f"notice: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"items": items, "new": [k for k in keys if k not in told], "error": error}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
