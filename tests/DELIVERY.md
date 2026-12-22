# Delivery check, by hand

The unit tests start the hook themselves. This checks that Claude Code starts it for a message from another session. Repeat it after a
Claude Code update: start a session named as the coordinator of a throwaway profile, in its own tmux server, with
`--plugin-dir <this repo> --setting-sources project`, send each report, and look in its transcript for the attachment of
`UserPromptSubmit` that starts with `# Procedure for`.

Last run: Claude Code 2.1.355, 2026-12-22, all pass.

| Case | How the report arrives |
|---|---|
| idle session | `SendMessage` |
| busy session | `SendMessage` during a command that runs for 25 s |
| two reports together | both during that command: one hook call for each |
| a dialog open | a bridge message; the hook runs when the dialog is answered |
| after a compaction | a bridge message; the start text comes back too |
| message by the bridge | as `[sender] [name] EVENT: ...`, to the inbox socket |
| resumed session | `claude --resume <id> "<report>"` |
| worker that wakes | first prompt `[park-watcher] WAKE: ...`, with the marker variable set |

Not tried: a message held because the two sessions have different permission modes.
