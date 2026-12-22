#!/usr/bin/env python3
"""event.py: UserPromptSubmit hook. When a report arrives, it adds the procedure of that report.

A report is `[<name>] <EVENT>: <line>` at the start of a message: the message is the prompt itself, or each
`<cross-session-message>` of a prompt that starts with one. The bridge may put its own `[sender] ` before it. Quoted anywhere else
it is not a report. The coordinator reads events/coordinator/, from anyone; a worker reads events/worker/, only from the coordinator
and from the watcher that wakes it.
"""
import contextlib
import json
import os
import pathlib
import re
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import coordinator_profile as prof  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
WATCHER = "park-watcher"
ENVELOPE = re.compile(r"""<cross-session-message\b(?:"[^"]*"|[^">])*>(.*?)</cross-session-message>""", re.S)
INTRO = re.compile(r"\s*(?:Another Claude session sent a message[^\n]*\n\s*)?<cross-session-message\b")
REPORT = re.compile(r"(?:\[[^\]\n]+\] )?\[([^\]\n]+)\] ([A-Z]+(?:[- ][A-Z]+)*):")


def messages(prompt):
    return ENVELOPE.findall(prompt) if INTRO.match(prompt) else [prompt]


def reports(prompt):
    """(sender, event) of each message that starts with a report, and of the further reports at the start of a line in it."""
    for message in messages(prompt):
        lines = message.strip().split("\n")
        if REPORT.match(lines[0]):
            for line in lines:
                m = REPORT.match(line)
                if m:
                    yield m[1], m[2].replace(" ", "-")


def log(line):
    folder = os.environ.get("CLAUDE_PLUGIN_DATA")
    if folder:
        with contextlib.suppress(OSError):
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "unknown-events.log"), "a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")


def main():
    payload = json.load(sys.stdin)
    path = prof.path_of(payload)
    found = list(dict.fromkeys(reports(payload.get("prompt") or "")))
    name = prof.session_name(payload) if found and prof.exists(path) else ""
    if not name:
        return
    try:
        p = prof.load(path)
    except prof.ProfileError:
        return
    kind = prof.kind(p, name)
    if kind == "named":
        return
    general = {own: event for event, own in p["event_names"].items()}
    texts = {}
    for sender, event in found:
        if kind == "worker" and sender != WATCHER and prof.kind(p, sender) != "coordinator":
            continue
        event = general.get(event, event)
        files = [f / kind / f"{event}.md" for f in (ROOT / "events", path.with_suffix("") / "events")]
        parts = [f.read_text(errors="replace").strip() for f in files if f.is_file()]
        if parts:
            texts[event] = f"# Procedure for {event}\n" + "\n".join(parts)
        else:
            log(f"{kind} got {event!r} from {sender!r}")
    if texts:
        text = prof.cut(prof.fill("\n\n".join(texts.values()), p), ROOT / "events" / kind)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}))


if __name__ == "__main__":
    prof.run(main)
