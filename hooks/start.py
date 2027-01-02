#!/usr/bin/env python3
"""start.py core|project|digest: SessionStart hook, one string per call.

core: the start text of the coordinator or of a worker. project: the settings of the profile and the project's own text.
digest: for the coordinator, the output of the command named in the profile. No profile, or a session with no name: nothing.
"""
import json
import os
import pathlib
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import coordinator_profile as prof  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
PANEL = """- **Where a dialog of a worker is answered: on top of your pane**, here, by {{owner}} alone. This goes before every text that says "in its window".
  You cannot see those buttons, so whenever a worker has or may have a dialog open, say "on top of this pane; if it has no buttons there, in
  the window of <worker>". Never answer one, and never carry an answer to one. An OWNER-TURN that only repeats such an answer needs no word from you."""
EXTRA = {"coordinator": "core-extra.md", "worker": "worker-extra.md", "named": "session.md"}


def settings(p):
    lines = ["# Settings of this project", f"- Coordinating session: `{p['coordinator']}`, with or without a number after it."]
    if p["language"]:
        lines.append(f"- Language with {p['owner']}: {p['language']}")
    if p["channel_words"]:
        words = "; ".join(f"{k}: \"{v}\"" for k, v in p["channel_words"].items())
        lines.append(f"- Words for the channels with {p['owner']}: {words}")
    if p["project_roots"]:
        lines.append("- Project roots: " + ", ".join(p["project_roots"]))
    if p["skills_off"]:
        lines.append("- Skills of this plugin not used here: " + ", ".join(p["skills_off"]))
    if p["relayed_go_projects"]:
        lines.append("- A relayed go counts as a go only in: " + ", ".join(p["relayed_go_projects"]))
        lines.append("- In those projects, under a relayed go or a standing permission (written, or said in your window for every time), this goes before the text on "
                     "roles: a standing permission needs no version and no head; a failed check is fixed and run again, not asked; a fix to the same work, and the head that it moves, does not undo the order and is not shown again. Ask when a check cannot be made "
                     "green, a review still says not to ship, or the step touches money, a deletion with no copy, secrets or real people's data.")
    else:
        lines.append("- A relayed go is never a go.")
    bridge = os.path.expanduser(p["bridge_client"])
    if os.path.isfile(bridge):
        lines.append(f"- Bridge client: `{bridge}`" + (f"; the peer coordinator is `{p['peer']}`" if p["peer"] else ""))
    else:
        lines.append("- Bridge: not available on this computer. Go on without it.")
    return "\n".join(lines)


def digest(p, project):
    command = [os.path.expanduser(a) for a in p["digest"]]
    try:
        r = subprocess.run(command, cwd=project, capture_output=True, text=True, errors="replace", timeout=12)
        out, why = r.stdout.strip() if r.returncode == 0 else "", f"exit {r.returncode}"
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        out, why = "", type(e).__name__
    return "# State digest (computed now, not stored)\n" + (out or f"Not available ({why}). Go on without it.")


def build(part, p, kind, path):
    """The text and where the whole of it can be read."""
    if part == "core" and kind != "named":
        source = ROOT / "core" / f"{kind}.md"
        text = source.read_text()
        if kind == "worker" and p["inbox"] is True:
            text += "\n" + (ROOT / "core/worker-steps.md").read_text()
        return prof.fill(text, p), source
    if part == "project":
        source = path.with_suffix("") / EXTRA[kind]
        texts = [] if kind == "named" else [settings(p)]
        if kind == "coordinator" and p["inbox"] is True:
            texts.append(prof.fill(PANEL, p))
        if source.is_file():
            texts.append(prof.fill(source.read_text(errors="replace").strip(), p))
        return "\n\n".join(texts), source
    if part == "digest" and kind == "coordinator" and p["digest"]:
        return digest(p, path.parents[2]), "the output of: " + " ".join(p["digest"])
    return "", ""


def main(part):
    payload = json.load(sys.stdin)
    path = prof.path_of(payload)
    name = prof.session_name(payload) if prof.exists(path) else ""
    if not name:
        return
    try:
        p = prof.load(path)
    except prof.ProfileError as e:
        if part == "core":
            print(json.dumps({"systemMessage": f"aidex-coordinator is off, its profile cannot be used: {e}"}))
        return
    text, source = build(part, p, prof.kind(p, name), path)
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": prof.cut(text, source)}}))


if __name__ == "__main__":
    prof.run(main, sys.argv[1])
