---
name: turns
description: >-
  Who holds each shared local resource (ports, compose projects, booted simulators, agent browser, review stacks) and how a
  turn on one is granted or refused. Use for "who has port 3000", "is anyone using the simulator", "can I start the dev
  server", "¿quién tiene el puerto 3000?", "¿alguien está usando el simulador?", and when a report is INFRA-ASK or
  INFRA-RELEASE. Not for the state of the sessions themselves, not for production or remote infrastructure, and not for
  starting, stopping or debugging a server or container.
---

# Turns

## Look first

Run it from the project folder, before every grant, refusal or answer about who holds something:

    python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/turns.py"

`--json` gives the same as data. It only reads. One row per listener (the profile's ports and project roots), compose project
and booted simulator, with its holder: a session, a session matched "(by folder)", the shared stack, or ORPHAN first.

- A line `unavailable: ...` names what could not be read, and a holder `unknown (...)` says why. That is not free: check it
  another way or say so.
- A line `not shown: ...` counts the compose projects outside the profile's folders: they may use what is asked for.
- A port that a container publishes shows the holder of its compose project, and the container as its command.
- Only the sessions of this account are listed. A session of another account shows as `unlisted claude pid ... (alive)`, or as
  ORPHAN when only a folder links it.
- An agent browser has no row of its own. Who holds it comes from the reports and the sessions.
- "(by folder)" and ORPHAN are leads. Sweep the sessions that may be using the thing: a last text that names it counts as a use.
- ORPHAN does not allow a stop. Nothing is stopped that you did not start, without the owner's go.

## One holder at a time

This holds for each port, simulator, agent browser and review stack.

| Request | Answer |
|---|---|
| INFRA-ASK, free | grant it, by message to the asker, and name the holder |
| INFRA-ASK, in use | tell the asker to wait and who has it; say when it is free |
| INFRA-RELEASE | free it; grant it to the first one waiting and tell that session |

A turn you granted wins over a row that says nobody holds it.

## Shared stack

The shared stack is never a turn: do not grant it. A restart of it is done by the coordinator only, once its users have
finished: tell the asker that you will do it and whom you wait for, warn those sessions, restart it, check that it answers,
and tell everyone it is back. A worker never stops, restarts or resets it.

## Review stack shared by two sessions

One session builds it and the others are its consumers. Before the first build, check that nothing of it exists (containers,
also stopped ones, and worktrees). The session granted first builds it; every later asker gets a grant to use it that names
the builder and its ports.

## Where the record is

No file stores who holds what: the grant or release that you state in this conversation is the record. Derive the holder from its
messages, the list of sessions and the script, and say it in your reply.
