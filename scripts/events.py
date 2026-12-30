"""events.py: one read of the targets of a park record, for watch.py; no waiting loop and no command line.

read() gives (events, snapshot, errors). An event is (kind, key, author, text, target, UTC time), kind being review, review_comment,
issue_comment or state; the state of a change is in `key`. Every field is one line without tabs or control characters, cut short.
A time is YYYY-MM-DDTHH:MM:SSZ, which park.py takes as `since`; times are compared in whole seconds.
errors has a line for each target that could not be read: a read that fails is never "nothing new", and the snapshot keeps what it had
of that target. Changes are read with `gh api`, tickets with the ticket_command of the profile. The caller keeps the snapshot only when
it wakes nobody.
"""
import concurrent.futures
import datetime
import json
import pathlib
import re
import subprocess
import sys
import threading
import time
import unicodedata

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sweep  # noqa: E402

LIMIT = 60  # seconds for each call
TEXT, NAME = 200, 80  # characters of a field that others write
KINDS = ("review", "review_comment", "issue_comment", "state")
PULL = re.compile(r"([\w.-]+/[\w.-]+)#([0-9]+)", re.A)
NEXT = re.compile(r'<https?://[^/>]+/(?:api/v3/)?([^>]+)>;\s*rel="next"')
HUNK = re.compile(r"@@ -[0-9,]+ \+[0-9,]+ @@")
LIMITED = "the hourly limit of the code host is used up"
PAGE = 100  # items of a list in one answer, the most the host gives
FILES = 300  # the compare of the host gives no more, so beyond that two diffs cannot be told equal


class Failed(Exception):
    pass


class Limited(Failed):
    """Nothing can be read for a while, and no target is to blame."""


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


class Hub:
    """The code host, read with `gh api` for many records. The answers of a round are shared among them; from one round to the next each is
    asked for with its ETag, and one that did not change costs nothing of the hourly limit. Over the limit nothing is asked until it ends."""

    def __init__(self, run=command, clock=time.time):
        self.run, self.clock, self.lock = run, clock, threading.Lock()
        self.kept, self.round, self.until, self.began = {}, {}, {}, clock()

    def begin(self):
        """A new round. What the last one did not ask for is forgotten, unless the limit kept it from asking."""
        if self.round and not any(t > self.began for t in self.until.values()):
            self.kept = {key: page for key, page in self.kept.items() if key in self.round}
        self.round, self.began = {}, self.clock()

    def page(self, path, env):
        """(the JSON of that path, the path of the next page or '')."""
        who = tuple(sorted((k, v) for k, v in (env or {}).items() if k.startswith(("GH_", "GITHUB_")) or k in ("HOME", "XDG_CONFIG_HOME")))
        with self.lock:
            asked, is_first = self.round.get((who, path)), (who, path) not in self.round
            if is_first:
                asked = self.round[who, path] = concurrent.futures.Future()
        if is_first:
            try:
                asked.set_result(self.ask(who, path, env))
            except Exception as e:
                asked.set_exception(e)
        return asked.result()

    def ask(self, who, path, env):
        if self.until.get(who, 0) > self.clock():
            raise self.limited(who)
        etag, value, after = self.kept.get((who, path), ("", None, ""))
        if isinstance(value, list) and len(value) >= PAGE and not after:
            etag = ""  # the ETag is of the body alone: a page after a full last one would never be heard of
        code, out, error = self.run(["gh", "api", "-i", *(["-H", f"If-None-Match: {etag}"] if etag else []), path], None, env)
        head, _, body = out.partition("\n\n")
        lines = head.split("\n")
        status = m[1] if (m := re.match(r"HTTP/\S+ ([0-9]{3})\b", lines[0])) else ""
        given = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        if etag and status == "304":
            return value, after
        if status in ("403", "429") and (given.get("x-ratelimit-remaining") == "0" or "retry-after" in given or "rate limit" in error):
            reset = given.get("x-ratelimit-reset", "") if given.get("x-ratelimit-remaining") == "0" else ""  # else it is of another limit
            ends = [int(v) + start for v, start in ((given.get("retry-after", ""), self.clock()), (reset, 0)) if v.isdecimal()]
            self.until[who] = min(max(ends[0] if ends else 0, self.clock() + 60), self.clock() + 3600)
            raise self.limited(who)
        if code or status != "200":
            raise Failed(f"gh api {path}: {clean(error or body or out) or f'exit {code}'}")
        try:
            value = json.loads(body)
        except ValueError as e:
            raise Failed(f"gh api {path}: {e}")
        after = m[1] if (m := NEXT.search(given.get("link", ""))) else ""
        with self.lock:
            self.kept[who, path] = given.get("etag", ""), value, after
        return value, after

    def limited(self, who):
        return Limited(f"{LIMITED}: changes are read again after {time.strftime('%Y-%m-%d %H:%MZ', time.gmtime(self.until[who]))}")

    def get(self, path, env):
        return self.page(path, env)[0]

    def all(self, path, env):
        """The items of a list, page after page."""
        found, path = [], f"{path}?per_page={PAGE}"
        while path:
            items, path = self.page(path, env)
            if not isinstance(items, list):
                raise Failed("gh api: not a list")
            found += items
        return found


def change(hub, env, target, me, now):
    """(events of one pull request, without those of bots and of the running account; its base branch)."""
    m = PULL.fullmatch(target)
    if not m:
        raise Failed(f"not a change: {clean(target)}")
    base, number = f"repos/{m[1]}", m[2]
    try:
        pr = hub.get(f"{base}/pulls/{number}", env)
        commit = hub.get(f"{base}/commits/{pr['head']['sha']}", env)["commit"]["committer"]["date"]
        state = f"{'merged' if pr['merged'] else pr['state']} draft={str(bool(pr['draft'])).lower()} head={pr['head']['sha']}"
        # A time still to come (the date of a commit) is none: it would be new at every park, and park.py refuses it as `since`.
        times = [utc(t) for t in (pr.get("merged_at"), pr.get("closed_at"), commit) if t and (seconds(t) or 0) <= now]
        found = [("state", clean(state), "", "", target, max(times, default=""))]
        for kind, path, text, at in (("review", f"pulls/{number}/reviews", "state", "submitted_at"),
                                     ("review_comment", f"pulls/{number}/comments", "path", "created_at"),
                                     ("issue_comment", f"issues/{number}/comments", "body", "created_at")):
            for item in hub.all(f"{base}/{path}", env):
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


def diff(hub, env, repo, base, head):
    """What a change brings, without the line numbers of its hunks."""
    answer = hub.get(f"repos/{repo}/compare/{base}...{head}", env)
    try:
        files = [(f["filename"], f["status"], HUNK.sub("@@", f["patch"]) if f.get("patch") else f["sha"]) for f in answer["files"]]
    except (KeyError, TypeError) as e:
        raise Failed(f"compare: {type(e).__name__} {e}")
    if len(files) >= FILES:
        raise Failed("compare: too many files")
    return files


def rebase_only(hub, env, new, kept, bases):
    """Whether all that is new is the head of changes whose diff against their base is the one of before."""
    pushes = []
    for kind, state, _, _, target, _ in new:
        old = kept.get(target) if kind == "state" and target in bases else None
        if not old:
            return False
        before, was = old[0].rsplit(" head=", 1)
        after, now = state.rsplit(" head=", 1)
        if before != after or was == now:
            return False
        pushes.append((target.split("#")[0], bases[target], was, now))
    try:
        return all(diff(hub, env, repo, base, was) == diff(hub, env, repo, base, now) for repo, base, was, now in pushes)
    except Limited:
        raise
    except Failed:
        return False


def read(record, profile, project, env, kept, run=command, now=None, hub=None):
    hub = hub or Hub(run)
    changes = [value for kind, value in record["targets"] if kind == "pr"]
    keys = [value for kind, value in record["targets"] if kind == "ticket"]
    found, bases, errors, failed = [], {}, [], set()
    now = time.time() if now is None else now
    for kind, value in record["targets"]:
        if kind not in ("pr", "ticket"):
            errors.append(f"{clean(value)}: a target of a kind that is not read")
    if changes:
        try:
            me = hub.get("user", env)["login"]
        except (Failed, KeyError, TypeError) as e:
            errors.append(str(e))
            failed.update(changes)
            changes = []
    for target in changes:
        try:
            lines, bases[target] = change(hub, env, target, me, now)
            found += lines
        except Limited as e:
            errors += [] if str(e) in errors else [str(e)]
            failed.add(target)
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
    try:
        new = [] if rebase_only(hub, env, new, states, bases) else new
    except Limited as e:  # they are pushes, and nobody can tell what they bring: looked at again after the limit
        errors += [] if str(e) in errors else [str(e)]
        failed.update(event[4] for event in new)
        found, new = [event for event in found if event[4] not in failed], []
    before = {t: v for t, v in states.items() if t in failed}
    snapshot = {"parkedAt": record["parkedAt"],
                "states": {**before, **{e[4]: [e[1], e[2], e[3]] for e in found if e[0] == "state"}},
                "seen": [list(s) for s in seen if s[2] in failed] + [[e[0], e[1], e[4]] for e in found if e[0] != "state"]}
    return new, snapshot, errors


def kept(path, parked_at):
    """The snapshot of this park, or {}: that of an earlier park of the same session says nothing."""
    found = sweep.record(path)
    return found if found and found.get("parkedAt") == parked_at else {}
