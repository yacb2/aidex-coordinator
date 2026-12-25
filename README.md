# aidex-coordinator

A Claude Code plugin for people who run many sessions at once. One session coordinates; the others, the workers, do one task
each and report to it. The plugin gives each kind of session a short start text, and adds the procedure of a report when that
report arrives, instead of loading every procedure at the start.

Status: early. It is not enabled anywhere by default and does nothing in a project without a profile.

## Install

`/plugin install aidex-coordinator --marketplace yacb2/aidex-coordinator`

## Kinds of session

| Kind | How it is known | What it gets at the start |
|---|---|---|
| Coordinator | its name is the coordinator name of the profile, with or without `(n)` | `core/coordinator.md`, the project's settings, a state digest |
| Worker | it has a name, and the marker variable of the profile is set | `core/worker.md`, the project's settings |
| Other session with a name | none of the above | the project's own `session.md`, or nothing |
| No name, or `claude -p` | no name | nothing |

## Reports

A report is one line at the start of a message: `[<session name>] <EVENT>: <text>`. When one arrives, a hook adds
`events/<kind>/<EVENT>.md` to that turn. The coordinator gets the procedures of its workers' reports; a worker gets only those of the
coordinator's messages and of its own wake. A report quoted inside another text adds nothing, and an event with no file is written to
`unknown-events.log` in the plugin's data folder.

## Skills

| Skill | What it does |
|---|---|
| `day` | what waits on the owner, what waits on others, and where a to-do goes |
| `open` | open a worker with a complete first prompt, its related work and the launch its name asks for |
| `park` | leave a session that waits on others: what wakes it is recorded and its process ends; the watcher that wakes it is not here yet |
| `sessions` | look at the sessions, reach one, show, detach or close it, parked ones too |
| `turns` | who holds each shared port, compose project and simulator, and how a turn is granted |

## Profile

One file per project: `<project>/.context/profiles/coordinator.json`. Every field is optional.

| Field | Default | What it is |
|---|---|---|
| `coordinator` | `"coordinator"` | name of the coordinating session |
| `peer` | `""` | name of a second coordinator, on another account |
| `owner` | `"the owner"` | what the texts call the person the sessions work for |
| `worker_marker` | `"AIDEX_COORDINATOR_WORKER"` | environment variable that marks a worker |
| `language` | `""` | language of the messages to the owner |
| `channel_words` | `{}` | what each channel is called with the owner |
| `event_names` | `{}` | the project's own name for an event, for example `{"NEEDS-OWNER": "NEEDS-ROBIN"}` |
| `project_roots` | `[]` | folders where the projects are; `turns` shows what listens or runs under them, and `sessions` the sessions in them (without it, those of the project folder) |
| `skills_off` | `[]` | skills of this plugin that this project does not use |
| `relayed_go_projects` | `[]` | projects where an approval passed on by the coordinator counts as the owner's |
| `bridge_client` | `""` | script that sends messages to another account |
| `digest` | `[]` | command and arguments whose output the coordinator gets at the start; runs in the project folder |
| `ports` | `[]` | shared ports `turns` always shows, for example `["3000"]` |
| `shared_stack` | `""` | folder of the compose project that everyone shares, the one its compose file runs in; `turns` marks it as shared and it is never a turn |
| `test_lock` | `""` | file that the end-to-end tests keep locked while they run; `sessions` says who has it, from the first line of `<file>.holder` |
| `window_commands` | `""` | folder with `open.sh`, `attach.sh`, `detach.sh` and `close.sh`, which move sessions between terminal windows; without it `sessions` opens and closes nothing and `open` prints the command to type |
| `tiler_space` | `""` | space that Tatami Grid tiles after each window command; not used where `tatami` is not installed |
| `launch_settings` | `{}` | Claude Code settings file by session name, for example `{"^review ": "launch/review.json"}`; the first expression found in the name counts |
| `worker_env` | `{}` | more environment variables for a worker, besides its marker; a `~` at the start of a value is expanded |
| `related_command` | `[]` | command that prints the work related to the references it gets (`shop#40`, `AC-12`); runs in the project folder. What it could not read it says in that same output, at its end: of more than 20 lines the prompt gets the first 15, the last 5 and how to see the rest |
| `park_check` | `[]` | command that tells whether the owner has a pending step on the targets of a park, given as `pr <owner/repo>#<n>` and `ticket <KEY>-<n>`: exit 4 and its text refuse the park, 0 lets it, anything else is said and lets it |
| `day_command` | `[]` | command of an app that keeps the day; `day` prints what it says, and makes its own list only without it or when it fails |
| `code_owners` | `[]` | GitHub accounts and organizations whose open changes `day` looks at, with `gh` |
| `tracker_command` | `[]` | command that prints one line for each thing of the tracker that waits on the owner |
| `ticket_command` | `[]` | command that reads tickets for the watcher, called with `<KEY>-<n>... since <UTC time>Z`; prints one line per event, tab separated: kind (`state`, `issue_comment`), key, author, text, ticket, UTC time. It leaves out what the running account or a bot wrote, and always prints the `state` line. Exit 0 when it read everything, else 1. Without it, a session cannot park on a ticket |
| `parked_folder` | `""` | folder of the records of parked sessions; without it, `tmp/parked` in Claude Code's folder, one for the account |
| `claude_command` | `["claude"]` | what starts Claude Code when a parked session wakes |
| `todo_command` | `[]` | command that keeps the owner's to-dos, called with `add <JSON>`, `close <JSON>` or `check`; prints JSON, `{"error": "..."}` when it fails. Without it the pane has no to-do tools |

`open.sh` is called as `open.sh --env K=V... [--settings <file>] <folder> <name> <prompt>`, the others with the name of the session.

In the fields that name a folder or a file, `~` is expanded and a relative path starts at the project folder. A `~` at the start
of a word of a command is expanded too, and the command runs in the project folder.

The folder `coordinator/` beside that file holds the project's own texts, all optional: `core-extra.md` (coordinator),
`worker-extra.md`, `session.md`, and `events/<kind>/<EVENT>.md`, added after the plugin's. In all of them, and in the plugin's texts, `{{coordinator}}`, `{{peer}}` and `{{owner}}` are replaced.

A profile can name a command that runs at session start: enable the plugin only in projects you trust, as with project hooks.

## Tests

`bash tests/run-all.sh`. A commit is checked for private terms by `.githooks/` (`git config core.hooksPath .githooks`); the list
of terms is not in this repo, so a clone without one skips that test.

## License

MIT
