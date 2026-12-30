"""The project's profile, `<project>/.context/profiles/coordinator.json`, with `coordinator.local.json` of this computer over it, and
the kind of session it makes of this one."""
import json
import os
import pathlib
import re
import subprocess

LIMIT = 9500
SETTINGS = "AIDEX_COORDINATOR_SETTINGS"  # the settings file a worker was opened with, so that park can record it
PROJECT = "AIDEX_COORDINATOR_PROJECT"  # for a worker opened in a folder with no profile: the project whose profile it uses
DEFAULTS = {
    "coordinator": "coordinator",
    "peer": "",
    "owner": "the owner",
    "worker_marker": "AIDEX_COORDINATOR_WORKER",
    "language": "",
    "channel_words": {},
    "event_names": {},
    "project_roots": [],
    "skills_off": [],
    "relayed_go_projects": [],
    "bridge_client": "",
    "digest": [],
    "ports": [],
    "shared_stack": "",
    "test_lock": "",
    "window_commands": "",
    "tiler_space": "",
    "launch_settings": {},
    "worker_env": {},
    "related_command": [],
    "park_check": [],
    "day_command": [],
    "status_command": [],
    "pane_sessions": "totals",
    "leave_out_terminals": [],
    "code_owners": [],
    "tracker_command": [],
    "ticket_command": [],
    "parked_folder": "",
    "other_parked_folders": [],
    "claude_command": ["claude"],
    "todo_command": [],
    "inbox": False,
}


TERMINALS = ("ghostty", "zed", "iterm2", "terminal", "kitty", "wezterm-gui", "alacritty", "code")  # as ps names them


class ProfileError(Exception):
    pass


def path_of(payload):
    project = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    return shared(os.environ.get(PROJECT) or project)


def shared(project):
    """The profile of a folder: that of its main checkout, never that of a worktree. A profile names commands that run with nobody asked,
    the watcher's too, and a worktree holds whatever branch is being looked at. load() says it when the main checkout cannot be found."""
    own = pathlib.Path(project)
    try:
        main = main_checkout(own)
        own = own if main == own.resolve() else main
    except (OSError, ValueError, RuntimeError):
        pass
    return own / ".context/profiles/coordinator.json"


def exists(path):
    """False only when nothing is there: a file that cannot be reached goes on to load(), which says why."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass
    return True


def main_checkout(project):
    """The same folder in the main checkout when it is in a git worktree, which has no ignored files; else the folder itself.
    ValueError for a worktree with no main checkout that can be told: of a bare repository, or of one whose .git is elsewhere;
    and for a submodule inside a worktree."""
    project = project.resolve()
    for top in (project, *project.parents):
        git = top / ".git"
        if git.is_file():
            text = os.fsdecode(git.read_bytes())
            m = re.fullmatch(r"gitdir: (.+)/\.git/worktrees/[^/\n]+\n?", text)
            if m:
                return pathlib.Path(os.path.normpath(top / m[1])) / project.relative_to(top)
            m = re.fullmatch(r"gitdir: (.+)\n?", text)
            admin = pathlib.Path(os.path.normpath(top / m[1])) if m else None
            # git writes `commondir` for a worktree alone, and keeps a submodule of a worktree below that folder. When the repository is
            # gone, the path is all that tells.
            if admin and (any((a / "commondir").is_file() for a in (admin, *admin.parents)) or "worktrees" in admin.parts and not admin.is_dir()):
                raise ValueError("a worktree of a repository with no main checkout")
            return project
        if git.is_dir():
            break
    return project


def local(path):
    """(the file of this computer, what it holds). Each field in it takes the place of the whole field of the shared profile."""
    try:
        file = main_checkout(path.parents[2]) / ".context/profiles/coordinator.local.json"
        found = exists(file)
    except (OSError, ValueError, RuntimeError) as e:
        raise ProfileError(f"{path}: its main checkout cannot be found: {e}")
    return file, checked(file) if found else {}


def load(path):
    return {**DEFAULTS, **checked(path), **local(path)[1]}


def looked_in(key):
    """(where an expression of launch_settings is looked for, the expression): 'work:' the references, 'folder:' the folder, else the name."""
    m = re.match("(work|folder):", key)
    return (m[1], key[m.end():]) if m else ("name", key)


def checked(path):
    """What one file holds, or ProfileError."""
    try:
        given = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise ProfileError(f"{path}: {e}")
    if not isinstance(given, dict):
        raise ProfileError(f"{path}: not a JSON object")
    for key, value in given.items():
        if key not in DEFAULTS:
            raise ProfileError(f"{path}: unknown field {key!r}")
        if type(value) is not type(DEFAULTS[key]):
            raise ProfileError(f"{path}: {key!r} must be {type(DEFAULTS[key]).__name__}")
        items = value.values() if isinstance(value, dict) else [] if isinstance(value, bool) else value
        if not all(isinstance(i, str) for i in items):
            raise ProfileError(f"{path}: {key!r} must hold only strings")
    for key in ("coordinator", "worker_marker"):
        value = given.get(key, DEFAULTS[key])
        if not value or value != value.strip():
            raise ProfileError(f"{path}: {key!r} is empty or has spaces around it")
    if given.get("pane_sessions", "totals") not in ("totals", "rows"):
        raise ProfileError(f"{path}: 'pane_sessions' must be \"totals\" or \"rows\"")
    if odd := [t for t in given.get("leave_out_terminals", []) if t not in TERMINALS]:
        raise ProfileError(f"{path}: 'leave_out_terminals' takes {', '.join(TERMINALS)}: not {odd[0]!r}")
    names = given.get("event_names", {})
    own = list(names.values())
    if not all(re.fullmatch(r"[A-Z]+(-[A-Z]+)*", n) for n in [*names, *own]) or len(set(own)) < len(own):
        raise ProfileError(f"{path}: 'event_names' takes capitals joined by hyphens, each own name once")
    if not all(re.fullmatch(r"[1-9][0-9]{0,4}", p) and int(p) <= 65535 for p in given.get("ports", [])):
        raise ProfileError(f"{path}: 'ports' takes port numbers from 1 to 65535")
    for pattern in given.get("launch_settings", {}):
        try:
            re.compile(looked_in(pattern)[1])
        except re.error as e:
            raise ProfileError(f"{path}: 'launch_settings' has {pattern!r}, not a regular expression: {e}")
    if not all(re.fullmatch(r"[A-Z_][A-Z0-9_]*", k) for k in given.get("worker_env", {})):
        raise ProfileError(f"{path}: 'worker_env' takes names of variables, in capitals")
    for key in ("related_command", "park_check", "day_command", "status_command", "tracker_command", "ticket_command", "claude_command", "todo_command"):
        if key in given:
            given[key] = [os.path.expanduser(a) for a in given[key]]
    if given.get("claude_command") == []:
        raise ProfileError(f"{path}: 'claude_command' is empty")
    # It runs in the worker's folder, where a file of the project may be that of somebody's branch.
    words = given.get("claude_command", [])
    if any(a.startswith(("./", "../")) or (n or "/" in a) and not a.startswith("/") and (path.parents[2] / a).exists() for n, a in enumerate(words)):
        raise ProfileError(f"{path}: 'claude_command' takes a path that is absolute or starts with ~")
    if "worker_env" in given:
        given["worker_env"] = {k: os.path.expanduser(v) for k, v in given["worker_env"].items()}
    folders = {"parked_folder": [given["parked_folder"]] if given.get("parked_folder") else [], "other_parked_folders": given.get("other_parked_folders", [])}
    for key in (k for k, values in folders.items() if not all(v.startswith(("/", "~")) for v in values)):
        raise ProfileError(f"{path}: {key!r} must be an absolute path or start with ~, so that every worktree has the same one")
    return given


def folder(path, value):
    """A path of the profile: `~` is expanded, and a relative one starts at the project folder."""
    return os.path.realpath(os.path.join(path.parents[2], os.path.expanduser(value))) if value else ""


def config():
    """Claude Code's folder for this account."""
    return pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")


def records(path, profile):
    """The folder of the park records, one for the account unless the profile names its own."""
    return pathlib.Path(folder(path, profile["parked_folder"]) or config() / "tmp/coordinator-parked")


def session_name(payload):
    """`session_title` of the hook input, else the name that someone gave the nearest claude process, from the session
    registry. Claude Code makes up a name for a session that has none; that one does not count."""
    if payload.get("session_title"):
        return payload["session_title"]
    pid = os.getppid()
    while pid > 1:
        row = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True).stdout.split(None, 1)
        if len(row) < 2:
            return ""
        if os.path.basename(row[1].strip()) == "claude":
            try:
                entry = json.loads((config() / f"sessions/{pid}.json").read_text())
                return str(entry["name"]) if entry["nameSource"] == "user" else ""
            except (OSError, ValueError, KeyError, TypeError):
                return ""
        pid = int(row[0])
    return ""


def kind(profile, name):
    """coordinator, worker or named. The marker alone is not enough: a headless run inherits it from the worker that started it,
    so the caller stops before this when there is no name."""
    if re.fullmatch(re.escape(profile["coordinator"]) + r"( \(\d+\))?", name, re.I):
        return "coordinator"
    return "worker" if os.environ.get(profile["worker_marker"]) else "named"


def fill(text, profile):
    for key in ("coordinator", "peer", "owner"):
        text = text.replace("{{" + key + "}}", profile[key])
    names = profile["event_names"]
    if names:  # all at once: one name may take the place of another
        any_name = "|".join(n.replace("-", "[- ]") for n in names)
        text = re.sub(rf"(?<![\w-])(?:{any_name})(?![\w-])", lambda m: names[m[0].replace(" ", "-")], text)
    return text


def cut(text, source):
    """Claude Code replaces an injected string above 10,000 characters by a short preview, so a longer one is cut here."""
    if len(text) <= LIMIT:
        return text
    note = f"\n[cut here: the whole text is in {str(source)[:500]}]"
    return text[: LIMIT - len(note)] + note


def run(main, *args):
    """A hook of this plugin never shows a traceback nor stops a session: what nobody foresaw becomes one line for the person."""
    try:
        main(*args)
    except Exception as e:
        print(json.dumps({"systemMessage": f"aidex-coordinator: {type(e).__name__}: {e}"}))
