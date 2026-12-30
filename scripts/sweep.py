#!/usr/bin/env python3
"""sweep.py [--json] [--changed] [<name>...]: the sessions under the profile's project roots, live and parked, the coordinator
aside: status, age, where each one shows, its last report and the head of its last text. A name is looked for in any folder.
--changed gives only what changed, is new or is gone since the last --changed; it keeps that in one file in Claude Code's tmp.
Otherwise read-only: the session registry, park records, transcript tails, ps. A record that the watcher claimed is `waking`.
"""
import datetime
import fcntl
import functools
import hashlib
import json
import os
import pathlib
import re
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import turns  # noqa: E402

TAILS = (2 * 1024 * 1024, 16 * 1024 * 1024)
SHOWN = 300  # characters of a text in the list; --json has it whole
LONG, KEPT = 15, 4000  # lines that make a text a result; characters of it that a park keeps
TABLE = re.compile(r"^\s*\|?\s*:?-+:?\s*\|[\s|:-]*$", re.M)
ASKS = ("NEEDS-OWNER", "PAGE-READY", "BLOCKED")
QUESTIONS = ASKS[:2]  # to the owner
STATES = (*ASKS, "NEEDS-TOOL", "POSTED", "UPDATE", "DONE")  # the reports that say how a session is
REPORT = re.compile(r"\[[^\]\n]+\] ([A-Z]+(?:-[A-Z]+)*):[ \t]*(.*)")
PROGRAM = re.compile(r"\[(?!Image|Pasted)[^\]\n]+\] ")  # a watcher or a coordinator that writes on the command line: "[name] ..."
ABDUCO = re.compile(r"(?:\S*/)?abduco -[acn] (\S+)")


run_utc = functools.partial(turns.run, TZ="UTC")  # the registry has the start of each process in UTC


def record(path):
    """The JSON object of a file, or None."""
    try:
        value = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def as_ms(stamp):
    try:
        return int(datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000)
    except (AttributeError, TypeError, ValueError):
        return None


def ago(ms, now):
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        return "at an unknown time"
    s = max(0, int(now - ms / 1000))
    return f"{s}s ago" if s < 60 else f"{s // 60}m ago" if s < 3600 else f"{s // 3600}h{s % 3600 // 60:02d}m ago"


def assistant_text(rec):
    parts = [b.get("text", "") for b in rec["message"]["content"] if b.get("type") == "text"]
    return " ".join(" ".join(parts).split())


def report_of(rec, general, events=STATES):
    for b in reversed(rec["message"]["content"]):
        if b.get("type") == "tool_use" and b.get("name") == "SendMessage":
            m = REPORT.match(b["input"].get("message") or "")
            event = general.get(m[1], m[1]) if m else ""
            if event in events:
                return {"event": event, "body": m[2].strip(), "at": as_ms(rec.get("timestamp"))}
    return None


def clip(text):
    """Its start and its end: a question is often the last thing said."""
    return text if len(text) <= SHOWN else f"{text[:SHOWN // 2]} ... {text[-SHOWN // 2:]}"


def owner_text(rec):
    """What a person wrote there, also queued during a turn, or "(answered a dialog)"; else ''. The first prompt of a session
    counts too: nothing in the transcript tells who passed it."""
    result = rec.get("toolUseResult")
    if isinstance(result, dict) and result.get("answers"):
        return "(answered a dialog)"
    said = rec.get("attachment") if rec.get("type") == "attachment" else rec if rec.get("type") == "user" else None
    if not said or rec.get("isMeta") or (said.get("origin") or {}).get("kind") != "human":
        return ""
    text = said["message"]["content"] if "message" in said else said.get("prompt") or "(no text)"
    if isinstance(text, list):
        text = " ".join(b.get("text", "") for b in text)
    text = " ".join(text.split()) or "(no text)"
    return "" if PROGRAM.match(text) else text


def transcript(path, general):
    """The last text, the last report, `before` (what it does not settle: a NEEDS-OWNER, or whatever an UPDATE came after), `questions`
    (by event, the newest of each question to the owner that no POSTED, DONE or message of his came after) and the owner's last
    message, from the end of the transcript. `partial`: no report in the part that was read, and there is more."""
    found = {}
    for tail in TAILS:
        found = {"text": None, "textAt": None, "report": None, "before": None, "questions": {}, "ownerText": None, "ownerAt": None,
                 "partial": False}
        reports_done = questions_done = False
        try:
            with open(path, "rb") as f:
                size = os.path.getsize(path)
                f.seek(max(0, size - tail))
                lines = f.read().split(b"\n")
        except OSError:
            return found
        for line in reversed(lines):
            if not any(word in line for word in (b'"assistant"', b'"human"', b'"answers"')):
                continue
            try:
                rec = json.loads(line)
                if rec.get("type") == "assistant":
                    if not found["text"] and (text := assistant_text(rec)):
                        found.update(text=text, textAt=as_ms(rec.get("timestamp")))
                    report = None if reports_done and questions_done else report_of(rec, general)
                    if report and not (questions_done or found["ownerAt"]):
                        if report["event"] in QUESTIONS:
                            found["questions"].setdefault(report["event"], report)
                        questions_done = report["event"] in ("POSTED", "DONE")
                    if report and not reports_done:
                        event, last = report["event"], found["report"]
                        if not last:
                            found["report"] = last = report
                        elif event == "NEEDS-OWNER" and not found["ownerAt"] or last["event"] == "UPDATE" and event in ASKS and not found["before"]:
                            found["before"] = report
                        # These settle what came before them. Behind any other report a question to the owner may still wait.
                        reports_done = event in ("NEEDS-OWNER", "POSTED", "DONE")
                elif not found["ownerAt"] and (text := owner_text(rec)):
                    found.update(ownerText=text, ownerAt=as_ms(rec.get("timestamp")))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            # Before the owner's last message no question is still open, once the last report and what it follows are known.
            if found["ownerAt"] and found["report"] and (found["report"]["event"] != "UPDATE" or found["before"]):
                reports_done = True
            if found["text"] and reports_done and found["ownerAt"]:
                break
        if (found["text"] and reports_done) or size <= tail:
            break
        found["partial"] = not found["report"]
    return found


def unseen_result(path):
    """(text, when, as written) of the last long text of the last turn, its end when it is very long; None when the owner began that turn or
    wrote in it, or it has none. A short line that closes the turn does not stand for it."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - TAILS[1]))
            lines = f.read().split(b"\n")
    except OSError:
        return None
    found = None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
            if owner_text(rec):
                return None
            if rec.get("type") == "assistant" and not found:
                for block in reversed(rec["message"]["content"]):
                    text = block["text"].strip() if block.get("type") == "text" else ""
                    if text.count("\n") + 1 >= LONG or TABLE.search(text):
                        found = text if len(text) <= KEPT else text[-KEPT:].partition("\n")[2] or text[-KEPT:], rec.get("timestamp")
                        break
            # A result of a tool, a skill that was loaded and the summary of a compaction are inside a turn.
            elif rec.get("type") == "user" and not rec.get("isCompactSummary") and (
                    rec.get("origin") or rec.get("promptSource") == "system"  # a schedule, or a notice of Claude Code
                    or not rec.get("isMeta") and isinstance(rec["message"]["content"], str)):
                return found
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return None  # the start of the turn was not read: it may be the owner's


def terminal_above(pid, procs):
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        name = os.path.basename(procs[pid][2]).lower()
        if name in prof.TERMINALS:
            return name
        pid = procs[pid][0]
    return "other"


def left_out(s, p):
    """Whether the profile leaves that session out: every terminal that shows it is one of leave_out_terminals."""
    shown = s.get("terminals") or []
    return bool(shown) and all(t in p["leave_out_terminals"] for t in shown)


def window_of(pid, procs):
    """(the terminal that shows the session, the pids of the abduco clients that do, the terminals of all); 'none' when its abduco session has
    no client; 'other' for anything else."""
    slot, p, seen = None, pid, set()
    while p in procs and p not in seen and not slot:
        seen.add(p)
        m = ABDUCO.match(procs[p][3])
        slot, p = m and m[1], procs[p][0]
    if not slot:
        shown = terminal_above(pid, procs)
        return shown, [], [shown]
    clients = [p for p, (parent, _, _, command) in procs.items() if parent > 1 and (m := ABDUCO.match(command)) and m[1] == slot]
    shown = [terminal_above(c, procs) for c in clients]
    return next((t for t in shown if t != "other"), "other" if clients else "none"), sorted(clients), sorted(set(shown))


def waits_on(r):
    """What a park record waits on: a message always wakes it too."""
    def each(key):
        return r[key] if isinstance(r.get(key), list) else []

    named = [" ".join(map(str, t)) if isinstance(t, list) else str(t) for t in each("targets")]
    return [*named, *(f"until {u}" for u in each("until")), *(f"file {f}" for f in each("files")), "a message"]


def collect(cfg, names, procs):
    """(sessions, ids of every live or parked session of the account, pids of live sessions whose file cannot be read)."""
    config, live, parked, unreadable, sessions = cfg["config"], set(), set(), [], []

    def add(s, **more):
        name, cwd = s.get("name"), str(s.get("cwd") or "")
        if not isinstance(name, str) or not name or prof.kind(cfg["profile"], name) == "coordinator":
            return
        if name in names if names else any(turns.below(turns.real(cwd), r) is not None for r in cfg["roots"]):
            path = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{s.get('sessionId')}.jsonl"
            sessions.append({"name": name, "id": s.get("sessionId"), "cwd": cwd, **more, **transcript(path, cfg["general"])})

    for f in sorted((config / "sessions").glob("*.json")):
        s = record(f)
        if not s and f.stem.isdigit() and int(f.stem) in procs:
            unreadable.append(int(f.stem))
        # A pid is used again after a while: the start time says that it is still the same process.
        if s and s.get("pid") in procs and procs[s["pid"]][1] == " ".join(str(s.get("procStart")).split()):
            live.add(s.get("sessionId"))
            shown, clients, terminals = window_of(s["pid"], procs)
            add(s, status=s.get("status") or "?", waitingFor=s.get("waitingFor"), updatedAt=s.get("updatedAt"),
                window=shown, clients=clients, terminals=terminals)
    # In this order: a newer park hides the claim of an older one, and a record of ours hides one of another system.
    for where, pattern, status in ((cfg["parked"], "*.json", "parked"), (cfg["parked"], "*.waking", "waking"), *((o, "*.json", "parked") for o in cfg["others"])):
        for f in sorted(where.glob(pattern)):
            r = record(f)
            if r and r.get("sessionId") not in live | parked:
                parked.add(r.get("sessionId"))
                add(r, status=status, waitsOn=waits_on(r), error=r.get("error"), updatedAt=as_ms(r.get("parkedAt")), window="none",
                    lastText=r.get("lastText"), lastTextAt=as_ms(r.get("lastTextAt")))
    return sorted(sessions, key=lambda s: s["name"]), live | parked, unreadable


def test_turn(lock):
    """Who runs the end-to-end tests: '' when the profile names no lock, 'free', or 'held' with the first line of <lock>.holder."""
    if not lock:
        return ""
    try:
        with open(lock) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return "free"
    except FileNotFoundError:
        return "free"
    except BlockingIOError:
        pass
    except OSError as e:
        return f"unknown ({e.strerror})"
    try:
        return "held: " + (pathlib.Path(lock + ".holder").read_text().split("\n")[0].strip() or "holder unknown")
    except (OSError, ValueError):
        return "held: holder unknown"


def changes(cfg, names, sessions, known, unreadable):
    """(what changed or is new, names of the gone), and keeps today's state for the next call. A session that is still there
    under another id, or in a file that cannot be read now, is not gone."""
    path = cfg["config"] / "tmp" / f"coordinator-sweep-{cfg['key']}.json"
    old = {k: v for k, v in (record(path) or {}).items() if isinstance(v, dict)}
    new = {s["id"]: {"name": s["name"], "state": [s["status"], s["report"], hashlib.sha1((s["text"] or "").encode()).hexdigest()]}
           for s in sessions}
    left = [k for k, v in old.items() if k not in new and k not in known and (not names or v.get("name") in names)]
    left = [] if unreadable else left
    kept = {k: v for k, v in old.items() if k not in left}
    gone = {str(old[k].get("name")) for k in left} - {s["name"] for s in sessions}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps({**kept, **new}))
    tmp.replace(path)
    return [s for s in sessions if old.get(s["id"]) != new[s["id"]]], sorted(gone)


def line(s, now, own):
    where = f"waits on {', '.join(s['waitsOn'])}" if s["status"] in ("parked", "waking") else {"none": "no window"}.get(s["window"], s["window"])
    head = [s["name"], s["status"] + (f" ({s['waitingFor']})" if s.get("waitingFor") else ""), ago(s["updatedAt"], now), where]
    lines = [" | ".join(head)]
    if s.get("error"):
        lines.append(f"  error: {s['error']}")
    if r := s["report"]:
        lines.append(f"  report {ago(r['at'], now)}: {own.get(r['event'], r['event'])}: {clip(r['body'])}")
    elif s["partial"]:
        lines.append("  no report in the part of its transcript that was read")
    if b := s["before"]:
        lines.append(f"  before it, {ago(b['at'], now)}: {own.get(b['event'], b['event'])}: {clip(b['body'])}")
    if s["ownerText"]:
        lines.append(f"  the owner wrote there {ago(s['ownerAt'], now)}: {clip(s['ownerText'])}")
    lines.append(f"  text {ago(s['textAt'], now)}: {clip(s['text'])}" if s["text"] else "  no text in its transcript")
    return "\n".join(lines)


def settings():
    path = prof.path_of({})
    if not prof.exists(path):
        raise prof.ProfileError(f"nothing to look at, no profile at {path}")
    p = prof.load(path)
    return {"profile": p, "config": prof.config(), "parked": prof.records(path, p),
            "others": [pathlib.Path(prof.folder(path, o)) for o in p["other_parked_folders"]], "general": {own: event for event, own in p["event_names"].items()},
            "roots": [prof.folder(path, r) for r in p["project_roots"] or ["."]], "lock": prof.folder(path, p["test_lock"]),
            "key": hashlib.sha1(str(path).encode()).hexdigest()[:12]}


def main(args, run=run_utc, now=None):
    names = [a for a in args if a not in ("--json", "--changed")]
    unknown = [a for a in names if a.startswith("--")]
    if unknown:
        print(f"sweep: unknown option {unknown[0]}")
        return 2
    try:
        cfg = settings()
    except prof.ProfileError as e:
        print(f"sweep: {e}")
        return 1
    ps_ok, procs = turns.processes(run)
    if not ps_ok:
        print("sweep: unavailable: ps, so no session can be told alive")
        return 1
    now = now or time.time()
    sessions, known, unreadable = collect(cfg, names, procs)
    turn, gone = "" if names else test_turn(cfg["lock"]), []
    seen = [s["name"] for s in sessions]
    if "--changed" in args:
        sessions, gone = changes(cfg, names, sessions, known, unreadable)
    detached = [s["name"] for s in sessions if s["window"] == "none" and s["status"] not in ("parked", "waking")]
    missing = [n for n in names if n not in gone and n not in seen]
    if "--json" in args:
        print(json.dumps({"sessions": sessions, "detached": detached, "gone": gone, "missing": missing,
                          "unreadable": unreadable, "test_turn": turn}, indent=1))
        return 0
    own = cfg["profile"]["event_names"]
    out = [f"test turn: {turn}"] if turn else []
    out += [line(s, now, own) for s in sessions] + [f"{n}: gone" for n in gone] + [f"{n}: no session with that name" for n in missing]
    out += [f"unreadable: the file of the live session with pid {pid}" for pid in unreadable]
    if not sessions and not gone and not missing and not unreadable:
        out.append("nothing changed" if "--changed" in args else "no session under the project roots")
    if detached:
        out.append("no window: " + ", ".join(detached))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
