"""Imported first by every tests/test_*.py: nothing a test starts can reach this computer's sessions, windows or jobs.

1. The environment starts clean: a worker session lends AIDEX_COORDINATOR_PROJECT to what it runs, and that stands for the profile of a
   real project, with its real window command. Only KEPT goes through, and HOME is an empty folder.
2. On macOS the run starts again inside `sandbox-exec`, which its children inherit: the real folders of Claude Code and launchd cannot be read
   or written, nor the sockets of its terminals; the commands that open a window, a session or a job cannot be run, by name or by path; and
   no signal leaves the run. What a test writes in its own temporary folder runs as ever. Elsewhere only the first layer exists."""
import atexit
import os
import pathlib
import pwd
import shutil
import sys
import tempfile

KEPT = ("PATH", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "SHELL", "TERM", "TZ")
INSIDE = "AIDEX_TESTS_ISOLATED"  # the pid that went in: the same one after exec, never that of another run
HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)  # not $HOME, which may be anything
TEMPORARY = os.path.realpath(tempfile.gettempdir())
FOLDERS = [f"{HOME}/{f}" for f in (".claude", ".claude.json", ".claude-work", ".config", ".local", ".abduco", ".hammerspoon", "Library/LaunchAgents",
                                   "Library/Application Support/command-center")]
FOLDERS += [f for f in ("/private/tmp/cc-socks", f"/private/tmp/tmux-{os.getuid()}", f"/private/tmp/claude-{os.getuid()}")
            if not f"{TEMPORARY}/".startswith(f"{f}/")]  # a session may have its temporary folder in the last one
COMMANDS = ("/bin/launchctl", "/usr/bin/osascript", "/usr/bin/open", "/usr/bin/automator")


def rules():
    return "\n".join((
        "(version 1)", "(allow default)",
        '(deny process-exec (regex #"/(claude|abduco|dtach|tmux|screen|zellij|ghostty|tatami|hs)$"))',
        f'(allow process-exec (subpath "{TEMPORARY}"))',
        '(deny process-exec (regex #"^(/System)?/Applications/([^/]+/)?[^/]+[.]app/Contents/MacOS/"))', "(deny lsopen)", "(deny appleevent-send)",
        "(deny signal)", "(allow signal (target same-sandbox))",
        *(f'(deny process-exec (literal "{c}"))' for c in COMMANDS),
        *(f'(deny file-read* file-write* process-exec network-outbound (subpath "{f}"))' for f in FOLDERS),
        '(allow process-exec (with no-sandbox) (literal "/bin/ps"))'))  # setuid: it runs in no sandbox, and only reads


def start():
    inside = os.environ.get(INSIDE) == str(os.getpid())
    kept = {k: os.environ[k] for k in KEPT if k in os.environ}
    os.environ.clear()
    os.environ.update(kept)
    if sys.platform == "darwin" and not inside:
        os.execve("/usr/bin/sandbox-exec", ["sandbox-exec", "-p", rules(), sys.executable, *sys.orig_argv[1:]], {**kept, INSIDE: str(os.getpid())})
    os.environ["HOME"] = tempfile.mkdtemp(prefix="home.")
    atexit.register(shutil.rmtree, pathlib.Path(os.environ["HOME"]), ignore_errors=True)


start()
