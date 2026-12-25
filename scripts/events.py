"""events.py: one read of the targets of a park record, for watch.py; no waiting loop and no command line.

read() gives (events, snapshot, errors). An event is (kind, key, author, text, target, UTC time), kind being review, review_comment,
issue_comment or state; the state of a change is in `key`. Every field is one line without tabs or control characters, cut short.
A time is YYYY-MM-DDTHH:MM:SSZ, which park.py takes as `since`; times are compared in whole seconds.
errors has a line for each target that could not be read: a read that fails is never "nothing new", and the snapshot keeps what it had
of that target. Changes are read with `gh api`, tickets with the ticket_command of the profile. The caller keeps the snapshot only when
it wakes nobody.
"""
import datetime
import json
import pathlib
import re
import subprocess
import sys
import time
import unicodedata

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sweep  # noqa: E402

LIMIT = 60  # seconds for each call
TEXT, NAME = 200, 80  # characters of a field that others write
KINDS = ("review", "review_comment", "issue_comment", "state")
PULL = re.compile(r"([\w.-]+/[\w.-]+)#([0-9]+)", re.A)
HUNK = re.compile(r"@@ -[0-9,]+ \+[0-9,]+ @@")
FILES = 300  # the compare of the host gives no more, so beyond that two diffs cannot be told equal


class Failed(Exception):
    pass


def command(argv, cwd, env):
    """(exit code, stdout, stderr); -1 when it did not run to its end."""
    try:
        r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=LIMIT)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return -1, "", str(e)
    return r.returncode, r.stdout, r.stderr


def clean(value, cap=TEXT):
    """One line with no tab or control character, so that no value can pass for another field or line."""
    text = "".join(" " if unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" else c for c in str(value or ""))
    return " ".join(text.split())[:cap]


def seconds(stamp):
    """Whole seconds of a time, or None. A session parks again with the time it was told, so no fraction counts."""
    ms = sweep.as_ms(stamp)
    return None if ms is None else ms // 1000


def utc(stamp):
    """The same time as park.py takes it, or ''."""
    at = seconds(stamp)
    return "" if at is None else datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def call(run, argv, cwd, env):
    code, out, error = run(argv, cwd, env)
    if code:
        raise Failed(f"{' '.join(argv[:3])}: {clean(error or out) or f'exit {code}'}")
    return out


def api(run, env, path, listed=False):
    """The JSON of `gh api`; a list comes page after page, one JSON value each."""
    out = call(run, ["gh", "api", *(["--paginate"] if listed else []), path], None, env).strip()
    decoder, pages, at = json.JSONDecoder(), [], 0
    try:
        while at < len(out):
            page, at = decoder.raw_decode(out, at)
            pages.append(page)
            at += len(out[at:]) - len(out[at:].lstrip())
    except ValueError as e:
        raise Failed(f"gh api {path}: {e}")
    if listed:
        if not all(isinstance(p, list) for p in pages):
            raise Failed(f"gh api {path}: not a list")
        return [item for page in pages for item in page]
    if len(pages) != 1:
        raise Failed(f"gh api {path}: no answer")
    return pages[0]


def change(run, env, target, me, now):
    """(events of one pull request, without those of bots and of the running account; its base branch)."""
    m = PULL.fullmatch(target)
    if not m:
        raise Failed(f"not a change: {clean(target)}")
    base, number = f"repos/{m[1]}", m[2]
    try:
        pr = api(run, env, f"{base}/pulls/{number}")
        commit = api(run, env, f"{base}/commits/{pr['head']['sha']}")["commit"]["committer"]["date"]
        state = f"{'merged' if pr['merged'] else pr['state']} draft={str(bool(pr['draft'])).lower()} head={pr['head']['sha']}"
        # A time still to come (the date of a commit) is none: it would be new at every park, and park.py refuses it as `since`.
        times = [utc(t) for t in (pr.get("merged_at"), pr.get("closed_at"), commit) if t and (seconds(t) or 0) <= now]
        found = [("state", clean(state), "", "", target, max(times, default=""))]
        for kind, path, text, at in (("review", f"pulls/{number}/reviews", "state", "submitted_at"),
                                     ("review_comment", f"pulls/{number}/comments", "path", "created_at"),
                                     ("issue_comment", f"issues/{number}/comments", "body", "created_at")):
            for item in api(run, env, f"{base}/{path}", listed=True):
                who = item.get("user") or {}
                login = who.get("login") or "unknown"
                if who.get("type") == "Bot" or login.endswith("[bot]") or login == me:
                    continue
                found.append((kind, clean(item["id"], NAME), clean(login, NAME), clean(item.get(text)), target, utc(item.get(at))))
        return found, pr["base"]["ref"]
    except (KeyError, TypeError, AttributeError) as e:
        raise Failed(f"{target}: an answer of another shape: {type(e).__name__} {clean(e)}")


def ticket_lines(run, env, profile, project, keys, since):
    if not profile["ticket_command"]:
        raise Failed("the profile names no 'ticket_command'")
    out = call(run, [*profile["ticket_command"], *keys, "since", since], project, env)
    found, states = [], []
    for line in out.split("\n"):
        if not line.strip("\r"):
            continue
        fields = line.split("\t")
        if len(fields) != 6:
            raise Failed(f"ticket_command: a line of {len(fields)} fields, not 6: {clean(line, NAME)}")
        kind, key, author, text, target, at = fields
        at = clean(at, NAME)
        if kind not in KINDS or target not in keys or (at or kind != "state") and seconds(at) is None:
            raise Failed(f"ticket_command: unknown kind, target or time: {clean(line, NAME)}")
        states += [target] if kind == "state" else []
        found.append((kind, clean(key), clean(author, NAME), clean(text), target, utc(at)))
    bad = [key for key in keys if states.count(key) != 1]
    return [event for event in found if event[4] not in bad], bad


def diff(run, env, repo, base, head):
    """What a change brings, without the line numbers of its hunks."""
    answer = api(run, env, f"repos/{repo}/compare/{base}...{head}")
    try:
        files = [(f["filename"], f["status"], HUNK.sub("@@", f["patch"]) if f.get("patch") else f["sha"]) for f in answer["files"]]
    except (KeyError, TypeError) as e:
        raise Failed(f"compare: {type(e).__name__} {e}")
    if len(files) >= FILES:
        raise Failed("compare: too many files")
    return files


def rebase_only(run, env, new, kept, bases):
    """Whether all that is new is the head of changes whose diff against their base is the one of before."""
    for kind, state, _, _, target, _ in new:
        old = kept.get(target) if kind == "state" and target in bases else None
        if not old:
            return False
        before, was = old[0].rsplit(" head=", 1)
        after, now = state.rsplit(" head=", 1)
        if before != after or was == now:
            return False
        repo = target.split("#")[0]
        try:
            if diff(run, env, repo, bases[target], was) != diff(run, env, repo, bases[target], now):
                return False
        except Failed:
            return False
    return True


def read(record, profile, project, env, kept, run=command, now=None):
    changes = [value for kind, value in record["targets"] if kind == "pr"]
    keys = [value for kind, value in record["targets"] if kind == "ticket"]
    found, bases, errors, failed = [], {}, [], set()
    now = time.time() if now is None else now
    for kind, value in record["targets"]:
        if kind not in ("pr", "ticket"):
            errors.append(f"{clean(value)}: a target of a kind that is not read")
    if changes:
        try:
            me = call(run, ["gh", "api", "user", "--jq", ".login"], None, env).strip()
        except Failed as e:
            errors.append(str(e))
            failed.update(changes)
            changes = []
    for target in changes:
        try:
            lines, bases[target] = change(run, env, target, me, now)
            found += lines
        except Failed as e:
            errors.append(f"{clean(target)}: {e}")
            failed.add(target)
    if keys:
        try:
            lines, bad = ticket_lines(run, env, profile, project, keys, utc(record["since"]))
            found += lines
            errors += [f"ticket_command: not one state line for {key}" for key in bad]
            failed.update(bad)
        except Failed as e:
            errors.append(str(e))
            failed.update(keys)
    # The same for the state of a ticket.
    found = [(*e[:5], "") if e[0] == "state" and e[5] and seconds(e[5]) > now else e for e in found]
    since, states, seen = seconds(record["since"]), kept.get("states", {}), {tuple(s) for s in kept.get("seen", [])}
    new = []
    for event in found:
        kind, key, author, text, target, at = event
        newer = bool(at) and seconds(at) > since
        if kind == "state":
            if [key, author, text] != states[target] if target in states else newer:
                new.append(event)
        elif newer and (kind, key, target) not in seen:
            new.append(event)
    before = {t: v for t, v in states.items() if t in failed}
    snapshot = {"parkedAt": record["parkedAt"],
                "states": {**before, **{e[4]: [e[1], e[2], e[3]] for e in found if e[0] == "state"}},
                "seen": [list(s) for s in seen if s[2] in failed] + [[e[0], e[1], e[4]] for e in found if e[0] != "state"]}
    return ([] if rebase_only(run, env, new, states, bases) else new), snapshot, errors


def kept(path, parked_at):
    """The snapshot of this park, or {}: that of an earlier park of the same session says nothing."""
    found = sweep.record(path)
    return found if found and found.get("parkedAt") == parked_at else {}
