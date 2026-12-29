---
name: open
description: >-
  Open a worker session for a ticket, a review or a task, with a complete first prompt and its related work. Use for "open a session
  for AC-12", "start the review of shop#40", "put someone on this bug", "abre una sesión para AC-12", "levanta la review de
  shop#40", "que alguien se ponga con esto", and when a finding needs its own session. Not for showing the window of a session
  that is already running, not for subagents, and not for work that you can do as a one-line answer.
---

# Open a worker

One worker, one ticket, review or task. Work that needs a page, a second round or code goes to one from its first step.

1. **Look first.** Sweep: if a session already has that work, reach it instead of opening another. Then read the ticket or the change
   at its source; the prompt says what it is today, not what somebody remembered.
2. **Name.** The ticket or change first, as it is written, then two or three words: `AC-12 login form`, `review shop#40`. The ticket is
   the one its branch will carry, never the parent. A session is never renamed.
3. **Prompt.** Copy the template to a temporary file: `.context/profiles/coordinator/worker-prompt.md` when the project has its own, else
   `${CLAUDE_PLUGIN_ROOT}/skills/open/worker-prompt.md`. Then fill every step, keeping its number and bold label; delete none. The worker
   knows nothing of this conversation: say who the people are, give paths and links whole, and put the limits the owner gave word for
   word. Leave `{{SIBLINGS}}` as it is, the script fills it.
4. **Open.**

       python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/open_worker.py" "<name>" --prompt-file <file> [--folder <dir>] [--work <reference>]

   `--dry-run` shows what it would run. `refused` says what to correct: correct it, do not open the session in another way. When it
   prints a command instead of `opened`, give the owner that command to type. `not confirmed` says that a window was asked for and no
   session is up: look at that window and at the sweep before you do anything else, a second try could open two.
5. **Several:** one at a time, two seconds apart. Before many at once, look at who holds the shared things they will need.
6. **After.** Tell each live sibling once, with a RELATED report that names the new session. Say in one line what you opened, and
   name what the script lists as `still waits on the owner`.
