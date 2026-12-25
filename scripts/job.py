#!/usr/bin/env python3
"""job.py {install | uninstall | status}: the launchd job that keeps watch.py up, one per account and records folder.

The job is that of the profile of CLAUDE_PROJECT_DIR (else of the folder it is run in). One resident python on purpose: macOS ties
its permission to control other apps to that process, so a new one for each pass would ask again.
Exit: 0 done, 1 cannot, 2 wrong call.
"""
import hashlib
import os
import pathlib
import plistlib
import re
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import events  # noqa: E402
import watch  # noqa: E402

LABEL = "com.aidex-coordinator.park-watch"
TRIES, SHOWN = 5, 5  # loads tried while launchd still takes the old job down; lines of the log that status shows
ABSENT = 113  # what `launchctl print` exits with for a job it does not have

SLEEP = time.sleep


class Cannot(Exception):
    pass


def run(argv):
    return events.command(argv, None, None)


def job():
    """(label, records folder, plist file) of the profile of this project."""
    path = prof.path_of({})
    profile = prof.load(path)
    records = prof.records(path, profile)
    label = f"{LABEL}.{prof.config().name.lstrip('.')}"
    if profile["parked_folder"]:
        label += f".{records.name}-{hashlib.sha1(str(records).encode()).hexdigest()[:6]}"
    label = re.sub(r"[^A-Za-z0-9._-]", "-", label)
    return label, records, pathlib.Path.home() / "Library/LaunchAgents" / f"{label}.plist"


def domain():
    return f"gui/{os.getuid()}"


def loaded(label):
    """What launchctl says of it, or None when it is not loaded."""
    code, out, error = run(["launchctl", "print", f"{domain()}/{label}"])
    if code not in (0, ABSENT):
        raise Cannot(f"launchctl cannot say whether {label} is loaded: {error.strip() or f'exit {code}'}")
    return None if code else out


def bootout(label):
    code, _, error = run(["launchctl", "bootout", f"{domain()}/{label}"])
    if code and loaded(label) is not None:
        raise Cannot(f"{label} was not unloaded: {error.strip()}")


def install(label, records, plist):
    parts = HERE.parts
    if ("plugins", "cache") in zip(parts, parts[1:]):
        raise Cannot(f"this copy is the cache of one version ({HERE}), which the next update leaves behind: use a checkout of the plugin")
    if why := watch.foreign(records):
        raise Cannot(why)
    running = loaded(label) is not None
    records.mkdir(parents=True, exist_ok=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "CLAUDE_CONFIG_DIR") if os.environ.get(k)}
    if running:
        bootout(label)
    plist.write_bytes(plistlib.dumps({
        "Label": label, "ProgramArguments": [sys.executable, "-I", str(HERE / "watch.py"), "--folder", str(records), "run"],
        "KeepAlive": True, "RunAtLoad": True, "StandardErrorPath": str(records / "watch.err"), "EnvironmentVariables": env}))
    for attempt in range(TRIES):
        code, _, error = run(["launchctl", "bootstrap", domain(), str(plist)])
        if not code:
            print(f"installed {label}: it watches {records}")
            return
        SLEEP(1)
    raise Cannot(f"{label} was not loaded, so no watcher runs now; {plist} stays: {error.strip()}")


def uninstall(label, records, plist):
    if loaded(label) is not None:
        bootout(label)
    plist.unlink(missing_ok=True)
    print(f"uninstalled {label}; the records in {records} stay")


def status(label, records, plist):
    said = loaded(label)
    pid = re.search(r"^\s*pid = ([0-9]+)", said or "", re.M)
    print(f"{label}: {'not loaded' if said is None else f'loaded, pid {pid[1]}' if pid else 'loaded, not running'}")
    print(f"records: {records}")
    file, fields = prof.local(prof.path_of({}))
    if fields:
        print(f"{file} replaces: {', '.join(sorted(fields))}")
    try:
        lines = (records / "watch.log").read_text(errors="replace").splitlines()[-SHOWN:]
    except OSError:
        lines = []
    print("\n".join(f"  {line}" for line in lines) if lines else "  nothing in watch.log")


def main(args):
    words = {"install": install, "uninstall": uninstall, "status": status}
    if len(args) != 1 or args[0] not in words:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        words[args[0]](*job())
    except (Cannot, prof.ProfileError, OSError) as e:
        print(f"job: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
