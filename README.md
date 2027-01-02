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

## The pane and the automatic report

A hooks module (`hooks/register.tsx`) adds two things, by the kind of session; in any other session it does nothing.

- **Coordinator:** a pane "Waiting on you" beside the chat lists what waits on the owner under one **NOW** heading, which says how many things wait
  and, when the rows of a `day_command` give minutes, how long they take. Under it come the classes of a `day_command`, each with its name and `gloss`
  and its rows in the command's order, then the sections of sessions, one row for each session, with a colour each (your decision, page to read, pull
  request, note), oldest first in each. One numbering runs through all of them. A row of a class shows its note, how long it has waited and the minutes
  it takes, and a short link. After them, without numbers, come what is **Blocked** (the coordinator's to clear, not counted in the title) and what
  closed sessions left open, not counted either, then how many work, wait on others, are parked or are idle. What could not be read is
  named. A question that a row of the day list stands for (the row says when it was `asked`) is drawn there alone. In doubt the row of its session stays too:
  a question with no such row, a block, a park error, an open dialog, a line that the coordinator set after the list, two live sessions with that
  name, or a list with no time or that could not be read. A row brings its session's window to the front, gives it one when it has none (a parked session is woken first), or opens its web link. `/waiting [refresh]` closes, opens or reads it
  again; the coordinator corrects a row with `set_rows`, and with a `todo_command` it has `add_todo` and `close_todo`.
  These calls pass the permission check like any other: auto mode judges them, and a mode that asks asks for them.
  Each thing that waits stays until its own event settles it: a question by `POSTED`, `DONE`, the owner writing there or `set_rows`; a block also by
  `UPDATE`; the coordinator's own line by `set_rows` or the owner writing there. That line is the text of the row of its session: what the session asked
  before it is not drawn, and what it asks later is drawn under it.
  What was settled and the coordinator's lines are kept with its conversation, so a restart that resumes it starts from them; a successor by
  handoff starts without them.
  A session counts as closed when a list that was read whole no longer has it; `set_rows` with `null` takes its row away.
  A live session that asks for the owner (a question, a page, an open dialog) and has no window gets one, in about half a minute and once for
  each ask: one that the owner closed comes back when that session asks again. A line of the coordinator opens none. Nothing opens while the
  screen is locked; it opens after the unlock. A last text that ends in a question, with no report, is such an ask too. The window that was opened
  this way goes again, and the session goes on without it, once the session has reported after your last word there, holds nothing of yours, no text
  waits unsent in its prompt (nor one put aside, nor one emptied with ctrl+c, until you send something there; when nobody can tell, it stays) and it was
  quiet for 10 minutes; not one that you pressed to see, nor one that you or a session opened, and only after 10 minutes with no key and no move of the mouse. It needs `window_commands`, and `tiler_space` for the new window not to take the keyboard.
  With `pane_sessions` as `"rows"`, below that comes one row for each other session, by how it goes (working, waiting on others, finished, idle,
  parked): the last thing said of it and when, and what is missing. That is the newest of the coordinator's line, its last report and its last words;
  `missing` comes from `set_rows`, and for a parked one from what it waits on. One whose last report is `DONE`, with nothing after it, says
  **can be closed**, or **still open** and why; a parked one that waits for nothing says so. Then the totals at the end are left out.
  On top it says what reaches nobody by itself: a live session stopped at a permission prompt or a sandbox request for 10 minutes, a message on the bridge that a session, live
  or closed, left unread for 3 minutes, and a parked session that
  did not wake in 3 tries. The coordinator is told of each once, in a turn of its own.
  A parked session whose last turn nobody of yours began, and that wrote something long there (15 lines, or a table), is listed for 24 hours with its
  first line; press it to read it in its window.
  With a `status_command`, a block at the foot of the pane shows what that command prints: a title, one row for each label with its items, and how old
  the data is (in the warning colour after 10 minutes). It is read every 2 minutes and on `/waiting refresh`. When it cannot be read, one line says why.
  `/waiting help` says what a press does on each kind of row.
- **Worker:** when a turn that the owner started ends with no report to the coordinator, the module sends `[<name>] OWNER-TURN: <start of the
  answer>`. A successor started from a handoff brief sends `RESUMED` at the end of its first turn if it sent none, and a report addressed to a
  coordinator that handed off goes to the current one.

The coordinator is the session with the coordinator name whose folder is the project or under `project_roots`; one elsewhere counts only when
all of that name share one folder.

## Answers from the coordinator

Off unless the profile has `"inbox": true`. Then each permission dialog and each dialog of questions of a worker is also drawn on top of the
coordinator's pane, whole: the session, its folder, the tool and every field. The owner answers it there or in the worker's window; the first answer counts.

- **Buttons only on what can be read.** The requests stand fixed on top, and the rest of the pane scrolls under them. One that does not
  fit there whole is only named, to be answered in its window. A press counts only 1.5 seconds
  after what is there was drawn there; that time starts anew when the pane comes back from behind another tab, from being closed or from a sleep of the
  computer, and, on a screen that is not the terminal, when it is drawn after a pause as long. A press counts only 2.5 seconds after the one before, so a key held down answers nothing more. In the terminal, an Enter
  counts only on the button that the owner went to with Tab or the arrows, and each new screen asks for that again: when a button goes, the keyboard falls on what took its place.
  With the keyboard in the pane, a button that sends at once asks for that of a click too, for the two cannot be told apart for certain: press Esc first. A choice among several
  questions, and the button that sends what is drawn again, ask only that the owner went to something of that request. Another button of the
  same request takes back an answer that is still on its way. A request that goes leaves its place empty for 10
  seconds, or while another waits below it, and no single key answers. A pane over the prompt, in a narrow terminal, has no buttons. Characters that are not plain are written as their number, `‹202e›`; `|` begins a field, `+` a line break
  inside it, `:` the rest of a long line.
- **A dialog of several questions** is asked one question at a time. Each choice stays in the pane, `Back` takes the last one away, and at the end all the
  questions stand there with their answers over one button that sends them together. The owner's own words go in the field under the options, for that
  question alone; they are drawn whole before anything is sent. When any of its screens would not fit there, it has
  no buttons from the start. An option pressed with words left in the field sends nothing and says so.
- **What a hook of yours asks** says so on a line that begins with `!`, with its reason or that it is not known. It is asked
  each time, also for a step that the owner has approved in a list. What a plugin above this one asks may have no such line.
- **The answer is signed** (Ed25519, `hooks/inbox/noble-ed25519`) with a key that is only in the memory of the coordinator's module, over the exact text
  that was drawn. The worker's module checks it against its own request. A file that another program writes there answers nothing.
- **Connecting a worker.** The first line of the pane is always five words made from the key: only that line counts. At the end of a turn that
  needed the owner, the worker's window asks which words are there, among others that no pane shows. Until then, its dialogs are answered in its window.
- **A restart of the coordinator, or a new version of this plugin, makes a new key**, and each open worker asks for the words once more. Nothing else can
  change the key that a worker trusts.
- **A request that was allowed in the worker's window** leaves the pane when it runs; one of a web tool or of an MCP server, when the turn ends. A press
  there does nothing any more, so the pane says what was sent, not what came of it.
- **The switch is read again** at each press that sends and at each dialog of a worker: switched off, no press counts and no other dialog is written, in open sessions
  too; one that was already open keeps its file until it ends. Switching it on reaches the sessions that begin after it.
- **Known limits:** a tab that was in front for less than a quarter of a second is not noticed, nor a pane that moves sideways at the same size. With
  the pane behind another tab in the terminal, it takes no press from another screen either. Whether the terminal's own window is in front is not known: a click that brings it forward may press what is there.
- **Only in the worker's window:** a plan, a question where several options can be ticked or with fields that the pane does not draw, a No with a reason, a tool of an MCP server with a
  field whose name has other signs than letters, digits, `_`, `.` and `-`, or has "hook" in it, and more than three requests of one session. A hook of yours that denies or blocks has the last word.
- **A No stops the turn of the worker**, as in its window: no step after it runs until somebody writes to that session, or a command that
  it had left in the background ends: Claude Code then starts a turn there. A No to a subagent stops the subagent alone, so it leaves no row. The pane
  then keeps a row for it, `STOPPED BY YOUR NO`, with what the No was to, from the next look at the sessions until it works again, parks or ends, or the
  coordinator sets another line for it (by name: of two sessions with one name, for both). The answer "No" to a question stops nothing, so it leaves no row.
- **When anything fails, the dialog stays in the worker's window**, never a Yes.
- **What it does not stop:** a worker that changes its own settings or the code of the plugin, a program that types in the owner's terminal, and a text that
  deceives the owner.

The requests are in `tmp/coordinator-inbox` in Claude Code's folder.

### Several steps with one Yes

Workers are told at their start, only with the switch on, to put every question to the owner in a dialog, because one in text has nothing to press here,
and how to ask for the steps of one job. There is no list of permissions, and nothing here answers for the owner. A worker puts the steps of one job in one question: each exact command on a line of
its own, numbered, with "Yes, these N steps" and "No". With auto mode, that answer is the owner's word for those commands, and its check lets them run. What
is not in the question, and what a hook asks for, is asked by itself. It is auto mode that compares, and a judgement can fail: it is no lock.

## The watcher

`scripts/watch.py` wakes parked sessions; launchd keeps it up (macOS) and `abduco` holds each woken session. From a checkout of the plugin, in the
project's folder:

    python3 <plugin>/scripts/job.py install     # also: status, uninstall

There is one job for each Claude Code account and records folder. Its log is `watch.log` in that folder. A session that ends before its first answer stays
parked, shows its error in the sweep and is tried again at growing intervals, at most hourly. To see a parked session now:
`python3 <plugin>/scripts/watch.py wake "<exact name>"`.

After an update of the plugin the watcher starts again by itself, within three minutes. When the new code does not start, the old one goes on and `watch.log`
says why. A session that nothing can wake, or a watcher that ends no pass while one is parked, is told to the coordinator once.

Pull requests are read once a pass for all the parked sessions that wait on them, and one that did not change costs nothing of GitHub's hourly limit.
When that limit is used up, by whatever program, nothing is asked until it starts again: `watch.log` says so in one line, and no session is in trouble.

Neither the job nor a woken session loads your shell. A variable that `gh`, your `ticket_command` or the session needs (for example
`GH_CONFIG_DIR`) goes in `worker_env`, so the record carries it. When the plugin is loaded with `CLAUDE_CODE_PLUGIN_DIRS`, that variable goes there too,
or the session wakes without the plugin. The job keeps the `PATH` of the shell that ran `install`. A folder with the `watch.log` or `.watch.lock` of another watcher is refused: give
this one its own with `parked_folder`. A `bridge_client` is called as `address <name>` and `read <address>`; `read`
prints `{"messages": [...]}` and marks nothing read. With `unread <session name>...`, which prints `{"unread": {"<session name>": [...]}}` and marks
nothing either, the pane also tells which messages nobody read; a client without it exits with 2.

## Skills

| Skill | What it does |
|---|---|
| `day` | what waits on the owner, what waits on others, and where a to-do goes |
| `open` | open a worker with a complete first prompt, its related work and the launch its name asks for |
| `park` | leave a session that waits on others: what wakes it is recorded, its process ends, and the watcher resumes it when that moves |
| `sessions` | look at the sessions, reach one, show, detach or close it, parked ones too |
| `turns` | who holds each shared port, compose project and simulator, and how a turn is granted |

## Profile

One file per project: `<project>/.context/profiles/coordinator.json`. Every field is optional.

A worker may be opened in a folder that has no profile, such as another repository: `open` gives it the project of its coordinator in
`AIDEX_COORDINATOR_PROJECT`. The plugin has to be loaded there too: enabled for the user, or by the file of
`launch_settings`; and the folder has to be under `project_roots`, or the pane and the sweep do not list it.

What differs on one computer goes beside it in `coordinator.local.json`, which git should ignore. Each field there replaces the whole field of the
shared file, a list or an object too; an empty value switches it off, except for `coordinator`, `worker_marker` and `claude_command`, which cannot
be empty. Write its paths absolute or from `~`: a git worktree uses the file of its main checkout (a worktree of a
bare repository, of a submodule or of one whose `.git` is elsewhere, and a submodule inside a worktree, have none that can be told: there the plugin says so and does nothing,
unless `AIDEX_COORDINATOR_PROJECT` names the project). `job.py status` says which fields it replaces.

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
| `window_commands` | `""` | folder with `open.sh`, `attach.sh`, `detach.sh` and `close.sh`, which move sessions between terminal windows; without it `sessions` opens and closes nothing and `open` prints the command to type. An optional `tags.sh` there gets one JSON object, `{"<session>": "YOU" \| "WORK" \| "WAIT" \| ""}`, to mark the tabs: at each change, and every two minutes for a window that was opened again. An optional `focus.sh <name>` brings the window of a session to the front, for a row of the pane that is pressed |
| `tiler_space` | `""` | space that Tatami Grid tiles after each window command; not used where `tatami` is not installed |
| `launch_settings` | `{}` | Claude Code settings file by session, for example `{"^review ": "launch/review.json"}`; the first expression that is found counts. It is looked for in the session's name; with `work:` before it, in the `--work` references; with `folder:`, in the name of the worker's folder (the project's, with no `--folder`): `{"folder:^web": "launch/web.json"}` |
| `worker_env` | `{}` | more environment variables for a worker, besides its marker; a `~` at the start of a value is expanded. A parked session wakes with them, and with nothing else of your shell: `ANTHROPIC_MODEL` here sets the model it wakes on, else it keeps the last one of its conversation |
| `related_command` | `[]` | command that prints the work related to the references it gets (`shop#40`, `AC-12`); runs in the project folder. It is asked before every worker that is opened with a reference in its name (the first one) or in `--work`, and any exit but 0 refuses to open it; `{{SIBLINGS}}` in the prompt only says where its output goes. What it could not read it says in that same output, at its end: of more than 20 lines the prompt gets the first 15, the last 5 and how to see the rest |
| `park_check` | `[]` | command that tells whether the owner has a pending step on the targets of a park, given as `pr <owner/repo>#<n>` and `ticket <KEY>-<n>`: exit 4 and its text refuse the park, 0 lets it, anything else is said and lets it |
| `day_command` | `[]` | command of an app that keeps the day; `day` prints what it says, and makes its own list only without it or when it fails. The pane draws JSON with `at` and `classes` (`[{id, label, rows: [{text, session, url, since, minutes, note, asked}]}]`) in its order; plain text is shown as it is. `asked` is when the question of `session` that the row stands for was asked, in ISO or in ms as the `at` of `sweep.py --json`: that question is then drawn here alone, else also in the row of its session. A class may have a `gloss`, a few words drawn after its name; a class with no rows is not drawn; `since` is shown as given, after "Waiting" |
| `status_command` | `[]` | command for the block at the foot of the pane; runs in the project folder, with 60 s at most. It prints `{"title": "TODAY", "at": "<ISO time>", "rows": [{"label": "Tickets", "items": ["In progress 5", {"text": "SLA AC-31 5 h", "color": "error"}]}]}`, or `{"error": "..."}`. `title` is `STATUS` when left out; `color` is `error`, `warning`, `success`, `suggestion` or `dim`, and any other is ignored; a row with no items is left out, and a label longer than 8 characters is cut. Without it nothing is drawn |
| `pane_sessions` | `"totals"` | `"rows"`: the pane also has a row for each session that does not wait on the owner; `"totals"`: only how many there are |
| `code_owners` | `[]` | GitHub accounts and organizations whose open changes `day` looks at, with `gh` |
| `tracker_command` | `[]` | command that prints one line for each thing of the tracker that waits on the owner. A line may start with its UTC time (`2026-01-05T10:00:00Z`) and a tab, and one that then starts with `<session name>: ` is drawn in the row of that session |
| `ticket_command` | `[]` | command that reads tickets for the watcher, called with `<KEY>-<n>... since <UTC time>Z`; prints one line per event, tab separated: kind (`state`, `issue_comment`), key, author, text, ticket, UTC time. It leaves out what the running account or a bot wrote, and always prints the `state` line. Exit 0 when it read everything, else 1. Without it, a session cannot park on a ticket |
| `parked_folder` | `""` | folder of the records of parked sessions, an absolute path or one that starts with `~`; without it, `tmp/coordinator-parked` in Claude Code's folder, one for the account |
| `leave_out_terminals` | `[]` | terminals whose sessions the pane leaves out, for those you open by hand in your editor: `ghostty`, `zed`, `iterm2`, `terminal`, `kitty`, `wezterm-gui`, `alacritty`, `code`. A session that another terminal shows too is not left out; a worker that you open only there is. One left out is not drawn, gets no window and no notice, and is never closed nor detached; the sweep in text still lists it. When its terminal ends and the session goes on, it counts as any other |
| `other_parked_folders` | `[]` | folders with the park records of another system, absolute or from `~`: the sweep lists those sessions, and nothing here wakes or changes them |
| `claude_command` | `["claude"]` | what starts Claude Code when a parked session wakes. It runs in the folder of that session: write a file in it by its whole path |
| `todo_command` | `[]` | command that keeps the owner's to-dos, called with `add <JSON>`, `close <JSON>` or `check`; prints JSON, `{"error": "..."}` when it fails. Without it the pane has no to-do tools |
| `inbox` | `false` | `true`: what a worker's dialogs ask is also in the coordinator's pane, and the owner can answer it there (see "Answers from the coordinator") |

`open.sh` is called as `open.sh --env K=V... [--settings <file>] <folder> <name> <prompt>`, the others with the name of the session.
`<prompt>` is short: the name, and the path of a private file with the first prompt, because every program of the computer can read the arguments of
another. The plugin in the new session puts the text in its place and removes the file; a session without the plugin is told to read it.

In the fields that name a folder or a file, `~` is expanded and a relative path starts at the project folder. A `~` at the start
of a word of a command is expanded too, and the command runs in the project folder.

The folder `coordinator/` beside that file holds the project's own texts, all optional: `core-extra.md` (coordinator),
`worker-extra.md`, `session.md`, and `events/<kind>/<EVENT>.md`, added after the plugin's; and `worker-prompt.md`, which takes the place of the
plugin's template of a first prompt (its steps, numbered from 2, are those that `open` asks for). In all of them but the template, and in the plugin's texts, `{{coordinator}}`, `{{peer}}` and `{{owner}}` are replaced.

A profile names commands that run with nobody asked, at the start of a session and in the watcher too: enable the plugin only in projects you
trust, as with project hooks. A session in a git worktree, where someone else's branch may be checked out, uses the profile and the texts of the main
checkout, never those of the worktree; a change of the profile counts once it is there. So look at a branch you do not trust in a worktree: checked
out in the main checkout, or in a submodule of it, its profile is the one in use.

## Tests

`bash tests/run-all.sh`. `tests/test-mod.sh` runs `claude plugin validate` and `claude plugin test`, and skips where `claude` has neither. A commit is checked for private terms by `.githooks/` (`git config core.hooksPath .githooks`); the list
of terms is not in this repo, so a clone without one skips that test.

## License

MIT
