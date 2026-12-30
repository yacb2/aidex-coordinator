---
name: park
description: >-
  Leave a session that waits on other people: it records what wakes it and its process ends with the turn. Use in a worker once its
  report is sent and nothing of the owner's is open, "park", "park until Monday", "wait for the review", "aparca esta sesión",
  "queda a la espera de la revisión", "despiértate el lunes"; and in the coordinator to pass a message or a new target to a parked
  session. Not for waiting on the owner, not for waits of minutes, and not for closing a finished session.
---

# Park

## Before
All of this holds, or you stay up:
- You wait on someone or something else: a review, a ticket, a date, a file. Waiting on the owner is not parking.
- The report of this turn is sent. After a POSTED, park; do not wait to be told.
- Nothing of the owner's is open here: no question, draft, go, page round that asks, nor a text or command to copy or run here. A text
  you sent to the coordinator to show does not count. "Ok" is not "done": check that it took effect.
- No command or agent of yours is still running, and the ports, simulator or browser you took are free, with INFRA-RELEASE sent.
- For a wait of minutes, a background command that ends when the thing is there is enough: do not park.

## Park
The last tool call of the turn, alone:

    python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/park.py" pr <owner/repo>#<n> ticket <KEY>-<n> since <time>Z

| Waits on | Words |
|---|---|
| a change or a ticket, one or more | `pr <owner/repo>#<n>`, `ticket <KEY>-<n>`, and `since`: the UTC time of the newest thing you read there, not now. After an action of your own there read it again first: your action counts too, or it would wake you |
| a date | `until <YYYY-MM-DDTHH:MM>`, local time |
| a file that appears or changes | `file <absolute path>` |
| only an answer from somebody | `message` |

They can go together. A message always wakes it. Name your siblings as targets too when their change moves yours.

- **Exit 4** says what of the owner's is open. Ask it here, in the right place, and stay up. `--answered` only when it was settled
  elsewhere or it is a text that the coordinator shows.
- **Any other exit but 0**: you are not parked, and the line says why. Exit 2 is the call: correct its words and call again. For the rest,
  correct what is yours (a reference with a typo, a file that is gone) and call once more; if it fails again, stay up and send BLOCKED
  with the command and the line. Do not end the process or leave a waiter in its place.
- After `parked: ...`, end with one line for the owner: what it waits on and what wakes it. Start nothing else: the process ends with
  the turn. If the owner writes, or
  you ask something, before that, the park is dropped; park again when you are done.

## Awake again
The first message says what moved. Read each surface whole, report, and park again with the time of the newest thing you read.

## From the coordinator
A parked session has no process, so `SendMessage` finds nobody.

- A message: through the project's bridge. With no bridge, `park.py tell "<exact name>" "<text>"`.
- One more thing to wait on: `park.py related "<exact name>" pr <owner/repo>#<n>`.
- One that has nothing left to wait for: `park.py end "<exact name>"`. Nothing wakes it then, and it says how to open its conversation again.
  A session that hands off while it parks needs no such thing: its `HANDOFF` report ends its park.
- A session that said `parked` and that the sweep still lists as live was not parked: `park.log` says why. It is in the profile's
  `parked_folder`, else in `tmp/coordinator-parked` in Claude Code's folder.
- It wakes with no window. When it asks for the owner, the pane of the coordinator opens one.
