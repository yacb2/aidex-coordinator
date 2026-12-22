# aidex-coordinator

A Claude Code plugin for people who run many sessions at once. One session coordinates; the others, the workers, do one task
each and report to it. The plugin gives each kind of session a short start text, and adds the procedure of a report when that
report arrives, instead of loading every procedure at the start.

Status: early. It is not enabled anywhere by default and does nothing in a project without a profile.

## Kinds of session

| Kind | How it is known | What it gets at the start |
|---|---|---|
| Coordinator | its name is the coordinator name of the profile, with or without `(n)` | `core/coordinator.md`, the project's settings, a state digest |
| Worker | it has a name, and the marker variable of the profile is set | `core/worker.md`, the project's settings |
| Other session with a name | none of the above | the project's own `session.md`, or nothing |
| No name, or `claude -p` | no name | nothing |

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
| `project_roots` | `[]` | folders where the projects are |
| `skills_off` | `[]` | skills of this plugin that this project does not use |
| `relayed_go_projects` | `[]` | projects where an approval passed on by the coordinator counts as the owner's |
| `bridge_client` | `""` | script that sends messages to another account |
| `digest` | `[]` | command and arguments whose output the coordinator gets at the start; runs in the project folder |

The folder `coordinator/` beside that file holds the project's own texts, all optional: `core-extra.md` (coordinator),
`worker-extra.md` and `session.md`. In them, and in the core texts, `{{coordinator}}`, `{{peer}}` and `{{owner}}` are replaced.

A profile can name a command that runs at session start: enable the plugin only in projects you trust, as with project hooks.

## Tests

`bash tests/run-all.sh`. A commit is checked for private terms by `.githooks/` (`git config core.hooksPath .githooks`); the list
of terms is not in this repo, so a clone without one skips that test.

## License

MIT
