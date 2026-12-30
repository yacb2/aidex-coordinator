#!/usr/bin/env python3
"""open_worker.py <name> --prompt-file <file> [--folder <dir>] [--settings <file>] [--work <reference>]... [--dry-run]
open_worker.py --template    where the template of the first prompt is

Opens a worker from a first prompt written on the steps of skills/open/worker-prompt.md, or of worker-prompt.md in the project's own
folder of texts. A worker in a folder with no profile gets this project's, by a variable. Refuses, opening nothing: a first line
that is not the name, a step missing, empty or as in the template, a name in use, {{SIBLINGS}} with no reference to look for.
The profile's related_command is asked whenever there is a reference, and refuses with any exit but 0. {{SIBLINGS}} becomes its output, or the
sessions that name the same work. The settings file comes from the name, the --work references or the folder, by launch_settings. With no
window_commands in the profile it prints the command for the owner to type.
Without --folder it opens in the project's folder: from a git worktree, in its main checkout.
The window command gets the name and the path of a private file with the prompt, never its text.
It says `opened` once the session is up, not when the window is.
"""
import argparse
import contextlib
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "hooks"), str(HERE)]
import coordinator_profile as prof  # noqa: E402
import turns  # noqa: E402
import window  # noqa: E402

PLACEHOLDER = "{{SIBLINGS}}"
FIRST, LAST = 15, 5  # lines of the related work kept in a prompt; the last ones may say what could not be read
TEMPLATE = HERE.parent / "skills/open/worker-prompt.md"
# The bold label is what tells a step from an item of a numbered list inside one.
STEP = re.compile(r"(?:#{1,6}\s+)?(\d+)\.\s+(?=\*\*)")
NUMBERED = re.compile(r"^(?:#{1,6}\s+)?\d+[.)]\s", re.M)
LABEL = re.compile(r"\*\*[^*\n]*:\*\*|\*\*[^*\n]+\*\*:")
REFERENCE = re.compile(r"(?:\w[\w.-]*/)?\w[\w.-]*#[0-9]+|[A-Z][A-Z0-9]*-[0-9]+", re.A)
LOOKS, PAUSE = 11, 3  # looks for the new session, and seconds between two: under load Claude Code takes a while to register
PROMPTS, POINTER = "tmp/coordinator-prompts", "Your first prompt is in this file: "  # hooks/register.tsx has both
KEPT = 86400  # seconds
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")

SLEEP = time.sleep


class Refused(Exception):
    pass


def split_steps(text, most=float("inf")):
    """{number: its lines without the label}, up to that many. The first line stands for step 1; each other step starts a line with its number and
    a bold label, in order, outside fences."""
    lines = text.split("\n")
    bodies, fenced = {1: [lines[0]]}, False
    for line in lines[1:]:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        m = None if fenced else STEP.match(line)
        if m and int(m[1]) == len(bodies) + 1 <= most:
            bodies[len(bodies) + 1] = [LABEL.sub("", line[m.end():], count=1)]
        else:
            bodies[len(bodies)].append(line)
    return bodies


def template_file(path):
    """The project's own template when it has one, else the plugin's."""
    own = path.with_suffix("") / "worker-prompt.md"
    return own if prof.exists(own) else TEMPLATE


def template_of(path):
    """The steps of the template."""
    source = template_file(path)
    try:
        text = source.read_text()
    except (OSError, ValueError) as e:
        raise Refused(f"the template cannot be read: {source}: {e}")
    steps, numbered = split_steps(text), NUMBERED.findall(text)
    if len(steps) < 2 and not numbered:
        raise Refused(f"the template has no steps, lines as '2. **Label:** text': {source}")
    if len(steps) - 1 != len(numbered):  # one that is not taken for a step would never be asked for
        raise Refused(f"the numbered lines of the template are not steps in order, '2. **Label:** text', '3. **Label:** text'...: {source}")
    return steps


def check_prompt(name, text, template):
    first = text.split("\n")[0]
    if first != name:
        raise Refused(f"the first line of the prompt must be the name alone: {name!r}, not {first!r}")
    bodies = split_steps(text, len(template))
    if len(bodies) < len(template):
        n = len(bodies) + 1
        raise Refused(f"the prompt has no step {n}. after step {n - 1}.: a step starts a line, as in '{n}. **Label:** text'")

    def bare(body):
        return re.sub(r"[\s*]", "", "".join(body))

    empty = [str(n) for n, body in bodies.items() if not bare(body)]
    if empty:
        raise Refused(f"empty step {', '.join(empty)}")
    same = [str(n) for n, body in bodies.items() if PLACEHOLDER not in "".join(template[n]) and bare(body) == bare(template[n])]
    if same:
        raise Refused(f"step {', '.join(same)} as it is in the template: write what holds for this worker")


def in_line(text):
    """What a command said, with the words of others in it: one line, with no key of a terminal."""
    return " ".join(CONTROL.sub("?", text.replace("\t", " ")).split())[:300]


def quote(text):
    return "\n".join("> " + line for line in text.split("\n"))


def siblings(p, project, name, works, sessions):
    wrong = [w for w in [*works, *references(name)] if not REFERENCE.fullmatch(w)]
    if wrong:
        raise Refused(f"{', '.join(map(repr, wrong))} is not a reference: --work takes shop#40 or AC-12")
    if not works and not references(name):
        raise Refused(f"the prompt has {PLACEHOLDER} and the name carries no reference: pass --work <shop#40 or AC-12>")
    if p["related_command"]:
        command = [*p["related_command"], *dict.fromkeys([*works, *references(name)])]
        try:
            r = subprocess.run(command, capture_output=True, text=True, timeout=120, cwd=project)
        except (OSError, subprocess.SubprocessError) as e:
            raise Refused(f"the related_command failed: {e}")
        if r.returncode:
            raise Refused(f"the related_command exited {r.returncode}: {in_line(r.stderr or r.stdout)}")
        if r.stderr.strip():
            print(f"related_command: {in_line(r.stderr)}", file=sys.stderr)
        lines = r.stdout.strip().split("\n")
        if len(lines) > FIRST + LAST:
            lines[FIRST:-LAST] = [f"({len(lines) - FIRST - LAST} more lines, not shown. All of them, from {project}: {shlex.join(command)})"]
        return "\n".join(lines) or "none found"
    wanted = set().union(*(turns.refs(w)[0] for w in works)) if works else set().union(*turns.refs(name))
    same = [f"- {s['name']} ({s['status']})" for s in sessions if set().union(*turns.refs(s["name"])) & wanted]
    return ("\n".join(same or ["- no session names the same work"])
            + "\nOnly the sessions under the project roots were looked at, not changes nor tickets.")


def references(name):
    """The changes of a name, or its ticket, whichever comes first, as a person writes them. What comes after is only mentioned."""
    found = [m[0] for m in re.finditer(r"(?:\w[\w.-]*/)?\w[\w.-]*#[0-9]+|\b[A-Z][A-Z0-9]*-[0-9]+\b", name) if REFERENCE.fullmatch(m[0])]
    return [f for f in found if "#" in f] if found and "#" in found[0] else found[:1]


def fits(key, args, project):
    """Whether an expression of launch_settings is found where it is looked for."""
    where, pattern = prof.looked_in(key)
    # The folder as it was given: a link counts by its own name.
    folder = os.path.normpath(os.path.join(project, os.path.expanduser(args.folder or ".")))
    texts = {"name": [args.name], "work": args.work or [], "folder": [os.path.basename(folder)]}[where]
    return any(re.search(pattern, t) for t in texts)


def plan(args):
    """(profile, arguments of the window command, sessions)."""
    path = prof.path_of({})
    p = prof.load(path)
    project = path.parents[2]
    try:
        text = pathlib.Path(args.prompt_file).read_text().strip("\n")
    except (OSError, ValueError) as e:
        raise Refused(f"the prompt file cannot be read: {e}")
    check_prompt(args.name, text, template_of(path))
    if prof.kind(p, args.name) == "coordinator":
        raise Refused(f"{args.name!r} is the name of the coordinator")
    found = window.look("sweep.py")
    if found is None:
        raise Refused("the sweep failed, so nobody knows whether the name is in use")
    same = window.look("sweep.py", args.name)
    if same is None:
        raise Refused("the sweep failed, so nobody knows whether the name is in use")
    if same["sessions"]:
        raise Refused(f"a session is already called {args.name!r}: reach that one, or choose another name")
    if same["unreadable"]:
        raise Refused(f"the name of the live session with pid {same['unreadable'][0]} cannot be read now, so it may be this one: try again")
    works = args.work or []
    if p["related_command"] and PLACEHOLDER not in text:  # it may say that this work is somebody else's, whatever the prompt shows
        if works or references(args.name):
            answer = siblings(p, project, args.name, works, found["sessions"])
            answer = CONTROL.sub("?", answer.replace("\t", "    "))
            print(f"related_command:\n{quote(answer)}", file=sys.stderr)  # what it could not read is in there
        else:
            print("related_command was not asked: the name carries no reference that it takes, and there is no --work", file=sys.stderr)
    if PLACEHOLDER in text:
        # Titles that others wrote: quoted, never a step.
        text = text.replace(PLACEHOLDER, quote(siblings(p, project, args.name, works, found["sessions"])))
    text = text.replace("\t", "    ")
    if CONTROL.search(text):  # a window command may type the prompt in a terminal, where a control character is a key
        raise Refused(f"the prompt has a control character: {CONTROL.search(text)[0]!r}")
    settings = args.settings or next((f for key, f in p["launch_settings"].items() if fits(key, args, project)), "")
    settings = prof.folder(path, settings)
    if settings and not os.path.isfile(settings):
        raise Refused(f"the settings file is not there: {settings}")
    folder = prof.folder(path, args.folder or ".")
    if not os.path.isdir(folder):
        raise Refused(f"the folder is not there: {folder}")
    lent = {} if has_profile(folder) else {prof.PROJECT: os.path.abspath(project)}
    if not lent and os.environ.get(prof.PROJECT):  # what this session was lent would win over the profile of that folder
        lent = {prof.PROJECT: ""}
    argv = []
    env = {**p["worker_env"], p["worker_marker"]: p["coordinator"], **({prof.SETTINGS: settings} if settings else {}), **lent}
    for key, value in env.items():
        argv += ["--env", f"{key}={value}"]
    return p, [*argv, *(["--settings", settings] if settings else []), folder, args.name, text], found["sessions"]


def by_hand(argv, prompt_file, dry):
    """The command that opens the worker, with the finished prompt in a file of its own beside the one given."""
    folder, name, text = argv[-3:]
    ready = pathlib.Path(prompt_file).resolve().with_suffix(f".{re.sub(r'[^A-Za-z0-9]+', '-', name)}.ready.md")
    if not dry:
        try:
            ready.write_text(text)
        except OSError as e:
            raise Refused(f"the finished prompt cannot be written: {e}")
    env = [argv[i + 1] for i, a in enumerate(argv[:-3]) if a == "--env"]
    settings = argv[argv.index("--settings"):][:2] if "--settings" in argv[:-3] else []
    return f'cd {shlex.quote(folder)} && env {shlex.join([*env, "claude", "--name", name, *settings])} "$(cat {shlex.quote(str(ready))})"'


def in_file(name, text):
    """(the file that holds the first prompt, what goes on the command line in its place). Arguments are open to every program of this computer
    for as long as the session lives. The plugin in the new session puts the text in its place (hooks/register.tsx) and removes the file."""
    folder = prof.config() / PROMPTS
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        for old in folder.glob("*.md"):  # of a window that never came up
            with contextlib.suppress(FileNotFoundError):  # a worker took it now
                if time.time() - old.stat().st_mtime > KEPT:
                    old.unlink()
        file = folder / f"{uuid.uuid4().hex}.md"
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
    except OSError as e:
        raise Refused(f"the first prompt cannot be written to a file: {e}")
    return file, f"{name}\n{POINTER}{file}\nThe plugin puts its text here by itself. If you read this line, it did not: read the whole file and do what it says. If it is gone, this session already had it: ask the coordinator what is next."


def waiting(sessions, own):
    """What the owner still has to read or answer, by session."""
    for s in sessions:
        r = s["before"] or s["report"]
        if r and r["event"] in ("NEEDS-OWNER", "PAGE-READY") and (s["ownerAt"] or 0) < (r["at"] or 0):
            yield f"{s['name']}: {own.get(r['event'], r['event'])}: {r['body']}"


def up(name):
    """'' once a live session has that name, else why nobody can say that it opened. The window command only says that it asked for a
    window: one that opened in another terminal, or that waits at a question of its own, starts no session."""
    seen = None
    for attempt in range(LOOKS):
        if attempt:
            SLEEP(PAUSE)
        seen = window.look("sweep.py", name)
        if seen and any(s["name"] == name and s["status"] not in ("parked", "waking") for s in seen["sessions"]):
            return ""
    if seen is None:
        return "the sweep failed, so nobody knows whether the session is up"
    return f"the window command ended well, but no session called {name!r} is up after {(LOOKS - 1) * PAUSE} s"


def has_profile(folder):
    """Whether a session in it would find a profile of its own that it can use."""
    try:
        prof.main_checkout(pathlib.Path(folder))
    except (OSError, ValueError, RuntimeError):
        return False
    return prof.exists(prof.shared(folder))


def main(argv):
    if argv == ["--template"]:
        path = prof.path_of({})
        try:
            prof.load(path)  # it refuses a worktree whose texts are those of a branch
        except prof.ProfileError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        print(template_file(path))
        return 0
    ap = argparse.ArgumentParser(prog="open_worker.py")
    ap.add_argument("name")
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--folder")
    ap.add_argument("--settings")
    ap.add_argument("--work", action="append")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        p, command, sessions = plan(args)
        typed = "" if p["window_commands"] else by_hand(command, args.prompt_file, args.dry_run)
        file = None
        if not typed and not args.dry_run:
            file, command[-1] = in_file(args.name, command[-1])
    except (Refused, prof.ProfileError) as e:
        print(f"refused, nothing opened: {e}", file=sys.stderr)
        return 1
    if args.dry_run:
        print(typed or "\n".join(command))
        return 0
    if typed:
        code = 0
        print(f"to type in a terminal, this project opens no windows:\n{typed}")
    else:
        code = window.main(["open", *command])
        # It may fail after the window is there; then the session still needs the file.
        if code and up(args.name) and window.look("sweep.py", args.name) is not None:
            file.unlink(missing_ok=True)
        why = f"the window command failed with {code}" if code else up(args.name)
        if why and not code:
            code, why = 1, f"not confirmed: {why}. Look at the window and at the sweep; do not open it again before, it could be two"
        print(why or f"opened: {args.name}")
    for line in waiting(sessions, p["event_names"]):
        print(f"still waits on the owner: {line}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
