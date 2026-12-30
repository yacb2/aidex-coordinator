#!/usr/bin/env python3
"""day.py [--json]: what waits on the owner now, and what waits on others, derived on every call; nothing is stored.

With a day_command in the profile (an app that keeps the day), it prints what that says. Without one, or when it fails, the list
comes from the sessions (their last reports, sweep.py), the changes on GitHub of the profile's code_owners, and the lines of
its tracker_command. What could not be read is named: a short list is not a quiet day.
"""
import concurrent.futures
import json
import pathlib
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import sweep  # noqa: E402
import window  # noqa: E402

GROUPS = {"owner": "Waits on you", "maybe": "Maybe waits on you: read it before you say so", "blocked": "Blocked, for the coordinator",
          "others": "Waiting on others", "finished": "Finished: check and close"}
CHANGES = {"asked": ["--review-requested=@me"], "back": ["--author=@me", "--review=changes_requested"],
           "approved": ["--author=@me", "--review=approved"]}
WHAT = {"asked": "your review is asked", "back": "changes were asked for on yours", "approved": "yours is approved"}
LIMIT = 50
TIMED = re.compile(r"(\d{4}-\d\d-\d\dT[\d:.]+Z)\t(.+)")
CHANGE = re.compile(r"(?:([\w.-]+)/)?([\w.-]*\w)#([0-9]+)")
QUESTION = re.compile(r"\?[\s*_)`\"'\u201d\u00bb]*$")


def output(command, cwd):
    """(stdout, what it said on stderr) or (None, why)."""
    try:
        r = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=90, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)[:200]
    if r.returncode:
        return None, ((r.stderr or r.stdout).strip().split("\n")[-1] or f"exit {r.returncode}")[:200]
    return r.stdout, r.stderr.strip().split("\n")[-1][:200]


def quoted(text):
    """Words that others wrote, a title or a line of the tracker: in quotes, and with no control character."""
    return json.dumps(text, ensure_ascii=False)


def noted(line):
    """(when, text) of a line of the tracker: it may start with its UTC time and a tab."""
    m = TIMED.fullmatch(line)
    at = sweep.as_ms(m[1]) if m else None
    return (at, m[2].strip()) if at else (None, line)


def changes(kind, owners, cwd):
    out, why = output(["gh", "search", "prs", *CHANGES[kind], "--state=open", "--draft=false", *(f"--owner={o}" for o in owners),
                       "--json", "repository,number,title,url,updatedAt", "--limit", str(LIMIT)], cwd)
    if out is None:
        return [], why
    try:
        rows = [{"ref": f"{c['repository']['name']}#{c['number']}", "whole": f"{c['repository']['nameWithOwner']}#{c['number']}", "title": c["title"], "url": c["url"], "at": sweep.as_ms(c["updatedAt"])}
                for c in json.loads(out)]
    except (ValueError, KeyError, TypeError):
        return [], "its answer cannot be read"
    return rows, f"only the first {LIMIT} were read" if len(rows) == LIMIT else ""


def session_rows(sessions, own):
    """(group, row) of what each session waits on, or was left with. A session can have more than one."""
    for s in sessions:
        row = {"where": s["name"], "at": s["textAt"], "url": ""}
        wrote, asked = s["ownerAt"] or 0, False
        if s["status"] == "waiting":
            asked = True
            yield "owner", {**row, "at": s["updatedAt"], "text": f"a dialog is open: {s['waitingFor'] or 'read it there'}"}
        for ask in (s["before"], s["report"]):
            if not ask or ask["event"] not in (*sweep.ASKS, "NEEDS-TOOL"):
                continue
            asked = True
            text, group = f"{own.get(ask['event'], ask['event'])}: {ask['body']}", "blocked"
            if ask["event"] in ("NEEDS-OWNER", "PAGE-READY"):
                group = "owner"
                if wrote >= (ask["at"] or 0) and wrote:
                    group, text = "maybe", f"{text} (the owner wrote there after it: {sweep.clip(s['ownerText'])})"
            yield group, {**row, "at": ask["at"], "text": text}
        if asked:
            continue
        question = (s["status"] in ("idle", "shell", "parked") and QUESTION.search(s["text"] or "") and wrote < (s["textAt"] or 0))
        if question:
            yield "maybe", {**row, "text": f"its last text ends in a question: {sweep.clip(s['text'])}"}
        if s["status"] == "parked":
            yield "others", {**row, "at": s["updatedAt"], "text": f"parked, waits on {', '.join(s['waitsOn'])}"
                             + (f" (error: {s['error']})" if s.get("error") else "")}
        elif s["status"] == "idle" and s["report"] and s["report"]["event"] == "DONE" and not question:
            yield "finished", {**row, "at": s["report"]["at"], "text": s["report"]["body"]}


def names_change(name, whole):
    """Whether a session's name has that very change, 'shop#4' or 'acme/shop#4'. A ticket SHOP-4 is another thing."""
    return any(whole.lower() == f"{owner or whole.split('/')[0]}/{repo}#{number}".lower() for owner, repo, number in CHANGE.findall(name))


def change_rows(found, sessions, asking):
    """(group, row) of each change, but those that a session is working on or already asks the owner about."""
    for kind, rows in found.items():
        for c in rows:
            holders = [s for s in sessions if names_change(s["name"], c["whole"])]
            if any(s["status"] == "busy" or s["name"] in asking for s in holders):
                continue
            who = f"session {holders[0]['name']} has it, {holders[0]['status']}" if holders else "no session has it"
            yield "owner", {"where": c["ref"], "at": c["at"], "url": c["url"], "text": f"{WHAT[kind]}, {who}: {quoted(c['title'])}"}


def build(p, project):
    """{"groups", "sessions", "unavailable"} without the app."""
    unavailable, lines = [], []
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        looked = pool.submit(window.look, "sweep.py")
        asked = {k: pool.submit(changes, k, p["code_owners"], project) for k in CHANGES} if p["code_owners"] else {}
        tracker = pool.submit(output, p["tracker_command"], project) if p["tracker_command"] else None
    swept = looked.result()
    if swept is None:
        unavailable.append("the sessions: the sweep failed")
    elif swept["unreadable"]:
        unavailable.append(f"the live session with pid {', '.join(map(str, swept['unreadable']))}")
    sessions = swept["sessions"] if swept else []
    found = {}
    for kind, future in asked.items():
        found[kind], why = future.result()
        if why:
            unavailable.append(f"GitHub, {WHAT[kind]}: {why}")
    if not asked:
        unavailable.append("GitHub: the profile names no code_owners")
    if tracker:
        out, why = tracker.result()
        lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
        if out is None:
            unavailable.append(f"the tracker: {why}")
        elif why:
            unavailable.append(f"the tracker, in part: {why}")
    else:
        unavailable.append("the tracker: the profile names no tracker_command")
    groups = {g: [] for g in GROUPS}
    for group, row in session_rows([s for s in sessions if s.get("window") not in p["leave_out_terminals"]], p["event_names"]):
        groups[group].append(row)
    asking = {r["where"] for r in groups["owner"]}
    for group, row in change_rows(found, sessions, asking):
        groups[group].append(row)
    unavailable += [f"what {s['name']} said, it could not be read or it said nothing yet" for s in sessions
                    if s["partial"] or not s["text"] and not s["report"]]
    for rows in groups.values():
        rows.sort(key=lambda r: r["at"] or 0)
    groups["owner"] += [{"where": "tracker", "at": at, "url": "", "text": quoted(text)} for at, text in map(noted, lines)]
    listed = {r["where"] for rows in groups.values() for r in rows}
    return {"groups": groups, "at_work": sorted(s["name"] for s in sessions if s["name"] not in listed), "unavailable": unavailable}


def render(day, now):
    lines = []
    for group, title in GROUPS.items():
        rows = day["groups"][group]
        if rows or group == "owner":
            lines.append(f"{title}: {len(rows)}")
        for r in rows:
            age = f" ({sweep.ago(r['at'], now)})" if r["at"] else ""
            lines.append(f"- {r['where']}{age}: {sweep.clip(r['text'])}" + (f" {r['url']}" if r["url"] else ""))
    if day["at_work"]:
        lines.append(f"The rest, {len(day['at_work'])}: {', '.join(day['at_work'])}")
    lines += [f"not looked at: {u}" for u in day["unavailable"]]
    return "\n".join(lines)


def main(args, now=None):
    if set(args) - {"--json"}:
        print("usage: day.py [--json]", file=sys.stderr)
        return 2
    path = prof.path_of({})
    try:
        if not prof.exists(path):
            raise prof.ProfileError(f"no profile at {path}")
        p = prof.load(path)
    except prof.ProfileError as e:
        print(f"day: {e}", file=sys.stderr)
        return 1
    failed = ""
    if p["day_command"]:
        out, failed = output([*p["day_command"], *args], path.parents[2])
        if out is not None and out.strip():
            print(out.rstrip("\n"))
            return 0
        failed = failed or "it said nothing"
    day = build(p, path.parents[2])
    if failed:
        day["unavailable"].insert(0, f"the app, so its reminders are missing here: {failed}")
    print(json.dumps(day, indent=1) if args else render(day, now or time.time()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
