---
name: sessions
description: >-
  Look at the sessions that are running or parked, reach one, show its window, detach it, or close it when it is finished. Use for
  "how are the sessions", "what is AC-12 doing", "which ones have no window", "show me the window of X", "close the finished
  ones", "¿cómo van las sesiones?", "¿qué hace la sesión de X?", "abre la ventana de X", "cierra las que terminaron", and before
  any statement about how a session is. Not for opening a new worker, not for what is pending for the owner today, and not for
  who holds a port or a container.
---

# Sessions

## Look

Run it from the project folder:

    python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/sweep.py" [--changed] [<name>...]

`--json` gives the same as data. All of them at the start of the day and after a handoff; `--changed` in between, which gives only
what changed since the last `--changed`; one name before you say anything about that session. A name is exact, and is found in any
folder.

- Status, age, and where it shows: a terminal, `no window` (it runs, nobody sees it), or what a parked one waits on.
- The last text wins over the last report. A question, a verdict or a blocker in it that no report announced goes to the owner.
- `before it` is a report that asked for something and has only UPDATEs after it: it still waits, unless the text says otherwise.
- `the owner wrote there` later than such a report: read what it says. An answer closes the question; the first prompt of a
  session also shows here, and it is no answer.
- `busy` works, `waiting` has a dialog open, `shell` ended its turn with a command running in the background.
- `test turn` says who runs the end-to-end tests now.
- `sweep: ...` instead of a list, `unreadable` and `no report in the part ...` mean that it could not look. That is not "nothing".
- Only the sessions of this account are listed.

## Reach

| The session is | How |
|---|---|
| live | `SendMessage`, by its exact name |
| parked | a message through the project's bridge; `SendMessage` finds nobody. It wakes with no window |
| of another account | a message through the project's bridge |

## Show, detach, close

    python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/window.py" show|attach|detach|close "<exact name>"

Never move a window in another way, and never end the process yourself.

- **show** is what a pressed row of the pane does: the window to the front, or a new one, and a parked session woken first. The
  window takes the keyboard: only when the owner asks to see that session.
- **attach** opens a window on a live session that has none. A parked one first has to wake: message it, and attach once the sweep
  lists it live, or `show` it.
- **detach** closes the window and the session goes on. Only for one that waits on others and holds no question for the owner.
- **close** ends the session for good. In this order:
  1. Sweep it. Its last text must say that it finished, and its item must be closed.
  2. Nothing of the owner's is left in it: no open question, no draft to send, no page to answer.
  3. Run it. `refused: ... it holds ...` names containers, ports or simulators still up: message the session to stop them, and
     close it when they are gone. `--keep` only when they must stay, and then say who has them now. `not looked at ...` and `holder unknown ...`
     name what could not be told: say it too, and turn to the turns skill for what stays up.
  4. Say in one line which ones you closed, and which ones you left and why.

  "Close the finished ones" gets no question back: close those that pass, name the others.
- A refusal is final for that moment. A busy session is not closed: ask to be told when it is idle (`notify_when_idle`) and sweep
  again then.
- With no `window_commands` in the profile, say which window the owner has to open or close by hand.
