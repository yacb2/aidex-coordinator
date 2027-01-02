// One module, two parts, by the kind of session: the pane in a coordinator, the automatic report in a worker, nothing in any
// other. It reads no profile: scripts/panel.py answers who the session is and what the pane shows.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import { aimed, answer, begin, drawnField, fieldOf, forget, give, givenTo, isTyping, keyed, look, merged, placed, pressedElsewhere, publicKeyOf, refill, show as showKey, shownWords, sighted, typing } from './inbox/coordinator'
import { NO, WORDS_ROWS, draw, isWords, sightOf } from './inbox/request'
import type { Choice, Given } from './inbox/request'
import { allowed, begun, checked, connect, endWaits, ended, waitForAnswer } from './inbox/worker'
import { DAY_STALE_MS, EMPTY, LINE_GROUPS, STOP_MS, age, applyDay, applyNo, applyReport, applyRows, applyStatus, applySweep, asksOf, freeOf, keptOf, restore, tags, view } from './pane/board'
import type { Entry, Going, Kind, Progress, Section } from './pane/board'
import { clean, linkLabel, webHref, wrapItems } from './pane/text'
import { PARK_WAKE, SUCCESSOR_KICKOFF, ownName, reportPattern, summary } from './report'
import type { Asked, Board, Draft, Kept, Status, StatusItem, Who } from '../types'

const PANE = 'waiting'
const TITLE = 'Waiting on you'
const COLUMNS = 80
const SESSIONS_MS = 30_000
const DAY_MS = 120_000
const DAY_TIMEOUT_MS = 270_000 // above what panel.py gives day.py
const ATTEND_TIMEOUT_MS = 600_000 // several windows, one after the other
const STATUS_TIMEOUT_MS = 90_000 // above what panel.py gives status_command
const LABEL_COLUMNS = 9
const TAGS_MS = 120_000 // sent again with no change: a window that was closed and opened again has lost its mark
const NOTICE_TIMEOUT_MS = 150_000 // above what notice.py gives the bridge and two looks at the processes
const KNOWN_ASKED = 60 // of the sessions the pane ever saw, the latest
const SAID_AT_ONCE = 10
const INBOX_MS = 1_000
const SIGHT_MS = 250
const BOARD_ROWS = 5 // what the requests leave to the rest of the pane, at least
const CONNECT_MS = 300 // once the turn is over: a question of ours never opens over another dialog
const DRAFT_MS = 60_000 // attend.py believes what was said in the last three minutes
const SHOW_MS = 150_000 // a parked session has a minute to come up before its window opens
const NEXT_TURN_MS = 2_000 // a prompt that waited for the turn starts the next one at once
// Keys of the person's theme, so that each reads on a dark and on a light one.
const COLORS: Record<Kind, string> = {
  decision: 'warning', page: 'suggestion', change: 'success', note: 'merged', app: 'suggestion', blocked: 'error', closed: 'inactive', result: 'suggestion',
}
const GOING: Record<Going, { title: string; color: string }> = {
  working: { title: 'Working', color: 'suggestion' }, waiting: { title: 'Waiting on others', color: 'merged' },
  finished: { title: 'Finished', color: 'success' }, idle: { title: 'Idle', color: 'inactive' }, parked: { title: 'Parked', color: 'inactive' },
}
const OWNER_ORIGINS = ['composer', 'bridge']
// What open_worker.py puts on the command line in the place of the first prompt.
const POINTER = /^([^\n]+)\nYour first prompt is in this file: (\/[^\n]+)\/([0-9a-f]{32}\.md)\n/
const TOOL = 'mcp__aidex-coordinator__'

const board = atom({ plugin: 'aidex-coordinator', key: 'board' } as const, EMPTY, { shape: 'board-7' })
// Comes back with the conversation; the board ends with the process.
const kept = atom({ plugin: 'aidex-coordinator', key: 'kept' } as const, null as Kept | null, { shape: 'kept-1' })

// What reaches nobody by itself, in lines ready to draw: read again every two minutes.
const unreached = atom({ plugin: 'aidex-coordinator', key: 'unreached' } as const, [] as string[], { shape: 'unreached-1' })

// In the state of the session, so that a reload of the plugin keeps it: the box reads as empty while something covers it.
const NOTHING: Draft = { isWritten: false, isAside: false }
/** The requests of the workers that the owner can answer in the pane. */
const requests = atom({ plugin: 'aidex-coordinator', key: 'requests' } as const, [] as Asked[], { shape: 'requests-2' })
const draft = atom({ plugin: 'aidex-coordinator', key: 'draft' } as const, NOTHING, { shape: 'draft-1' })

const saying = new Set<string>()

let known: Who | null = null
let asking: Promise<Who | null> | null = null
let sentTags = '{}'
let tagsAt = 0
let isKeepFailed = false
let isKeyUnsaid = false
const running: Record<string, Promise<void> | undefined> = {}
const isAskedAgain: Record<string, boolean> = {}

// Reports that arrived before the kind of this session was known.
let early: { text: string; at: number }[] = []
// `opening`: the first line of the prompt this process started with, while nothing else was typed into that turn.
const turn = { isOwner: false, isReported: false, isSuccessor: false, isResumed: false, opening: null as string | null }
// The text of a prompt of the owner's typed into a turn that had already reported: that report does not cover it.
let debt: string | null = null
let pending: string[] = []
let nextIsOwner = false
let isFirstTurn = true
let turns = 0
let isDraftFailed = false
let lastTold = '' // the last message of `tell`
let promptFile: string | null = null
let drafting: Promise<void> = Promise.resolve()

async function run($: EngineInterface, argv: string[], timeoutMs: number) {
  return $.process.run(argv, { timeoutMs, env: { CLAUDE_PROJECT_DIR: await $.session.root() } })
}

const script = ($: EngineInterface, name: string) => ['python3', '-I', `${$.plugin.root}/scripts/${name}`]

const lastLine = (text: string) => text.split('\n').map(l => l.trim()).filter(l => l !== '').at(-1)

const why = (error: unknown) => (error instanceof Error ? error.message : String(error))

/** The JSON object panel.py prints, or `{ error }`. */
async function panel($: EngineInterface, args: string[], timeoutMs: number): Promise<any> {
  try {
    const out = await run($, [...script($, 'panel.py'), ...args], timeoutMs)
    let value: any
    try {
      value = JSON.parse(out.stdout)
    } catch {}
    if (typeof value?.error === 'string') return value
    if (out.exitCode !== 0 || value === null || typeof value !== 'object') return { error: lastLine(out.stderr) ?? `exit ${out.exitCode}` }
    return value
  } catch (error) {
    return { error: why(error) }
  }
}

async function who($: EngineInterface): Promise<Who | null> {
  const answer = await panel($, ['who', await $.session.id()], 20_000)
  return typeof answer.kind === 'string' && answer.kind !== 'none' ? (answer as Who) : null
}

/** One write at a time, each of the newest board, and only when it changed: every write joins the transcript.
 *  A board not swept yet may still lack what comes back with the conversation. A refused write stops nothing else. */
const remember = ($: EngineInterface) => once('keep', async () => {
  const b = await read($, board)
  if (b.sweptAt === null) return
  const now = keptOf(b)
  try {
    if (JSON.stringify(now) !== JSON.stringify(await read($, kept))) await update($, kept, () => now, { lasts: 'transcript' })
    isKeepFailed = false
  } catch (error) {
    if (!isKeepFailed) $.ui.log(`aidex-coordinator: a restart will lose the corrections of the pane: ${why(error)}`)
    isKeepFailed = true
  }
})

/** Who this session is: asked until it is known, then kept. */
function identify($: EngineInterface): Promise<Who | null> {
  if (known !== null) return Promise.resolve(known)
  asking ??= who($)
    .then(async found => {
      const before = await read($, kept)
      known = found
      if (found === null) return found
      const held = early
      early = []
      if (found.kind === 'worker' && found.drafts) {
        const folder = found.drafts
        void apart($, sayDraft($, folder))
        $.clock.every(DRAFT_MS, () => void apart($, tick('draft', () => sayDraft($, folder))))
      }
      if (found.kind !== 'coordinator') return found
      await update($, board, (b: Board) => held.reduce((out, r) => applyReport(out, r.text, found.events, r.at), restore(b, before)))
      await openPane($, found)
      return found
    })
    .catch(error => {
      $.ui.log(`aidex-coordinator: ${why(error)}`)
      return null
    })
    .finally(() => {
      asking = null
    })
  return asking
}

/** The first prompt that a worker was opened with, from its file; or null when the text is no such pointer. The file goes when the turn
 *  ends: a prompt that is dropped, or a hook that took too long, must not lose it. */
async function takePrompt($: EngineInterface, text: string): Promise<string | null> {
  const [, name, folder, file] = POINTER.exec(text) ?? []
  if (file === undefined || (await identify($))?.prompts !== folder) return null
  try {
    const path = `${folder}/${file}`
    const prompt = await $.fs.read(path)
    if (prompt.split('\n')[0] !== name) return null
    promptFile = path
    return prompt
  } catch (error) {
    $.ui.log(`aidex-coordinator: the first prompt was not read: ${why(error)}`)
    return null
  }
}

/** Whether the prompt box of this worker is empty, never what is in it: its window does not go while a text waits there. */
async function sayDraft($: EngineInterface, folder: string) {
  try {
    await drafting
    const { isWritten, isAside } = await read($, draft)
    const { text } = await $.prompt.read()
    await $.fs.write(`${folder}/${await $.session.id()}`, isWritten || isAside || text !== '' ? 'text' : 'empty')
    isDraftFailed = false
  } catch (error) {
    if (!isDraftFailed) $.ui.log(`aidex-coordinator: the window of this session will stay: ${why(error)}`)
    isDraftFailed = true
  }
}

/** One after the other, in the order of what happened in the box; a key that changes nothing writes nothing. */
function noteDraft($: EngineInterface, change: (d: Draft) => Draft): Promise<void> {
  const note = drafting.then(async () => {
    const before = await read($, draft)
    const now = change(before)
    if (now.isWritten !== before.isWritten || now.isAside !== before.isAside) await update($, draft, () => now)
  })
  drafting = note.catch(() => {})
  return note
}

/** Never two runs of the same work at once: one asked for during a run follows it. */
function once(key: string, work: () => Promise<void>): Promise<void> {
  if (running[key] !== undefined) {
    isAskedAgain[key] = true
    return running[key]!
  }
  running[key] = (async () => {
    do {
      isAskedAgain[key] = false
      await work()
    } while (isAskedAgain[key])
  })().finally(() => {
    running[key] = undefined
  })
  return running[key]!
}

async function redraw($: EngineInterface) {
  await remember($)
  const now = await $.clock.now()
  const b = await read($, board)
  const count = view(b, now).entries.length
  const title = count > 0 ? `${TITLE} · ${count}` : TITLE
  const pane = (await $.ui.panes()).find(p => p.id === PANE)
  if (pane && pane.title !== title) await $.ui.open({ id: PANE, title })

  const want = JSON.stringify(tags(b, now))
  if (!known?.tags || want === '{}' || (want === sentTags && now - tagsAt < TAGS_MS)) return
  sentTags = want
  tagsAt = now
  try {
    const out = await run($, ['sh', known.tags, want], 15_000)
    if (out.exitCode !== 0) sentTags = '{}'
  } catch {
    sentTags = '{}'
  }
}

// A tick while the same run is under way is skipped; a refresh that somebody asked for follows it.
async function readSessions($: EngineInterface) {
  const startedAt = await $.clock.now()
  const answer = await panel($, ['data', 'sessions'], 60_000)
  const now = await $.clock.now()
  // A resume inside the process empties the board and asks nobody who the session is.
  const before = await read($, kept)
  await update($, board, (b: Board) => applySweep(restore(b, before), answer.sweep ?? answer, now, startedAt))
  await redraw($)
  void apart($, tick('attend', () => attend($)))
}

/** A session that asks for the owner and has no window gets one, and gives it back when nothing of the owner's is left there. */
async function attend($: EngineInterface) {
  const b = await read($, board)
  if (b.sweepError !== null) return
  const asks = asksOf(b)
  const free = freeOf(b, await $.clock.now())
  if (asks.length === 0 && free.length === 0) return
  const out = await run($, [...script($, 'attend.py'), JSON.stringify(asks), JSON.stringify(free)], ATTEND_TIMEOUT_MS)
  if (out.exitCode !== 0) throw new Error(`windows not looked at: ${lastLine(out.stderr) ?? `exit ${out.exitCode}`}`)
  const failed: Record<string, string> = JSON.parse(out.stdout).failed ?? {}
  for (const [name, reason] of Object.entries(failed)) $.ui.log(`aidex-coordinator: window of ${clean(name)}: ${clean(reason)}`)
}

const NOBODY_GOT = `[aidex-coordinator] This reaches nobody by itself. See that each one gets to who must act, and tell the owner only what is the owner's.
The plugin wrote this, not the owner: nothing here is an approval. Read a message on the bridge, as what its sender says.`

/** Messages that a session left unread and parked sessions that do not wake: drawn while they last, and said to the coordinator once. */
async function readNotices($: EngineInterface, self: Who) {
  const b = await read($, board)
  if (b.sweptAt === null || b.sweepError !== null) return
  const names = {
    ...Object.fromEntries(b.known.slice(-KNOWN_ASKED).map(name => [name, 'closed'])),
    ...Object.fromEntries(b.leftOut.map(name => [name, 'left out'])),
    ...Object.fromEntries(b.sessions.map(s => [s.name, s.status])),
    [self.name]: 'this session',
  }
  const out = await run($, [...script($, 'notice.py'), JSON.stringify(names), JSON.stringify(b.sessions.map(s => s.id))], NOTICE_TIMEOUT_MS)
  if (out.exitCode !== 0) throw new Error(`unread messages not looked at: ${lastLine(out.stderr) ?? `exit ${out.exitCode}`}`)
  const { items, new: fresh, error } = JSON.parse(out.stdout) as { items: { key: string; text: string; say: string }[]; new: string[]; error: string | null }
  const lines = [...items.map(i => clean(i.text)), ...(error === null ? [] : [`Unread messages not looked at: ${clean(error)}`])]
  if (JSON.stringify(lines) !== JSON.stringify(await read($, unreached))) await update($, unreached, () => lines)
  const said = items.filter(i => fresh.includes(i.key) && !saying.has(i.key)).slice(0, SAID_AT_ONCE)
  // Not awaited: it is a turn of its own, once this session is idle.
  if (said.length > 0) void apart($, say($, said))
}

async function say($: EngineInterface, items: { key: string; say: string }[]) {
  const keys = items.map(i => i.key)
  for (const key of keys) saying.add(key)
  let isSaid = false
  try {
    const result = await $.prompt.submit({ text: [NOBODY_GOT, ...items.map(i => `- ${clean(i.say)}`)].join('\n') })
    isSaid = result.drop === undefined
  } finally {
    if (!isSaid) for (const key of keys) saying.delete(key)
  }
  if (!isSaid) return
  // The keys stay in `saying`: when they cannot be written down, this process does not repeat them all the same.
  const out = await run($, [...script($, 'notice.py'), '--told', JSON.stringify(keys)], 20_000)
  if (out.exitCode !== 0) $.ui.log(`aidex-coordinator: a restart may repeat a notice: ${lastLine(out.stderr) ?? `exit ${out.exitCode}`}`)
}

async function readDay($: EngineInterface) {
  const answer = await panel($, ['data', 'day'], DAY_TIMEOUT_MS)
  await update($, board, (b: Board) => applyDay(b, answer.day ?? answer))
  await redraw($)
}

async function readStatus($: EngineInterface) {
  const answer = await panel($, ['data', 'status'], STATUS_TIMEOUT_MS)
  await update($, board, (b: Board) => applyStatus(b, answer.status ?? answer))
  await redraw($)
}

const refreshStatus = ($: EngineInterface) => once('status', () => readStatus($))
const refreshSessions = ($: EngineInterface) => once('sessions', () => readSessions($))
const refreshDay = ($: EngineInterface) => once('day', () => readDay($))
const tick = (key: string, work: () => Promise<void>) => (running[key] === undefined ? once(key, work) : undefined)

/** Work that nobody waits for. It may outlive the session or a reload of the plugin, and then every call on `$` is refused, the log too. */
async function apart($: EngineInterface, work: Promise<unknown> | undefined) {
  try {
    await work
  } catch (error) {
    try {
      await $.ui.log(`aidex-coordinator: ${why(error)}`)
    } catch {}
  }
}

async function checkTodos($: EngineInterface) {
  const out = await panel($, ['todo', 'check'], 300_000)
  if (out.error !== undefined) $.ui.log(`aidex-coordinator: to-do check failed: ${out.error}`)
  else if (Array.isArray(out.closed) && out.closed.length > 0) await refreshDay($)
}

/** What the owner can do with each kind of row that this pane draws. */
const help = (self: Who) => [
  'Press a row of the pane with the mouse. Nothing here answers or closes anything' + (self.inbox ? ', but the buttons of a request.' : '.'),
  '- A row with a session: shows its window. Without one, it opens one; a parked session wakes first, which may take a minute.',
  '- A link: opens in the browser.',
  '- A row with neither: only text. Tell the coordinator what you decide, or that it is done.',
  '- A number: names its row when you write to the coordinator ("3: yes").',
  ...(self.rows ? ['- CAN BE CLOSED: that session finished. STILL OPEN: it finished too, but something is left. To close one, tell the coordinator.'] : []),
  ...(self.inbox ? ['- YOUR ANSWER IS NEEDED: read the request and press one of its buttons. One without buttons is answered in its window.'] : []),
  '/waiting opens or closes the pane; /waiting refresh reads it again now.',
].join('\n')

async function openPane($: EngineInterface, self: Who) {
  await $.command.register({
    name: 'waiting',
    description: 'Open or close the pane of what waits on you; "refresh" reads it again now, "help" says what each row does',
    argumentHint: '[refresh|help]',
  })
  await $.tool.register({
    name: 'set_rows',
    description:
      'Sets the group and a one-line text for sessions on the waiting pane. One call can carry every row. ' +
      'PARKED, WORKING, WAITING_ON_OTHERS and IDLE rows are only counted; a NEEDS_YOU line is the text of the row of ' +
      'that session, in place of what it asked before. A newer report is drawn under it; group null clears it.' +
      (self.rows
        ? ' This pane also has a row for each session that does not wait on the owner: with each UPDATE, POSTED or DONE, set in one ' +
          'call how it goes (line) and what is missing. For one that is done and stays open on purpose, missing says why.'
        : ''),
    inputSchema: {
      type: 'object',
      properties: {
        rows: {
          type: 'array',
          minItems: 1,
          items: {
            type: 'object',
            properties: {
              session: { type: 'string', description: 'Session name' },
              group: { enum: [...LINE_GROUPS, null] },
              line: { type: 'string', description: 'One plain sentence' },
              ...(self.rows ? { missing: { type: 'string', description: 'What is still missing for it to finish, one plain sentence' } } : {}),
            },
            required: ['session', 'group'],
          },
        },
      },
      required: ['rows'],
    },
  })
  if (self.todo) {
    await $.tool.register({
      name: 'add_todo',
      description: "Adds a to-do for the owner. check is optional and lets the project's command close it by itself.",
      inputSchema: {
        type: 'object',
        properties: {
          text: { type: 'string', description: 'One plain sentence, 200 characters at most' },
          check: { type: 'object', properties: { kind: { type: 'string' }, arg: { type: 'string' } }, required: ['kind', 'arg'] },
        },
        required: ['text'],
      },
    })
    await $.tool.register({
      name: 'close_todo',
      description: "Closes a to-do by id. by 'owner' when the owner says it is done; without by, in this session's name.",
      inputSchema: {
        type: 'object',
        properties: { id: { type: ['integer', 'string'] }, by: { enum: ['owner'] } },
        required: ['id'],
      },
    })
  }
  void $.ui.open({ id: PANE, title: TITLE, columns: COLUMNS })
  if (self.inbox) void apart($, openInbox($, self.inbox))
  $.clock.every(SESSIONS_MS, () => void apart($, tick('sessions', () => readSessions($))))
  $.clock.every(DAY_MS, () => {
    void apart($, tick('day', () => readDay($)))
    if (self.status) void apart($, tick('status', () => readStatus($)))
    if (self.todo) void apart($, tick('todo', () => checkTodos($)))
    void apart($, tick('notices', () => readNotices($, self)))
  })
  void apart($, refreshSessions($))
  void apart($, refreshDay($))
  if (self.status) void apart($, refreshStatus($))
  if (self.todo) void apart($, once('todo', () => checkTodos($)))
}

async function openInbox($: EngineInterface, folder: string) {
  await update($, requests, () => []) // what an earlier process drew was for another key
  await begin()
  $.clock.every(SIGHT_MS, () => void apart($, tick('sight', () => watchPane($)))) // of its own: the folder may take long to answer
  $.clock.every(INBOX_MS, () => void apart($, tick('inbox', () => readInbox($, folder))))
  $.clock.every(SESSIONS_MS, () => void apart($, tick('claim', () => claimInbox($, folder))))
  await claimInbox($, folder)
}

async function claimInbox($: EngineInterface, folder: string) {
  const self = await askAgain($)
  if (self.kind !== 'coordinator' || known === null) return
  if (Boolean(self.inbox) !== Boolean(known.inbox)) {
    known = { ...known, inbox: self.inbox } // the switch was moved since this session began
    forget() // while it was off nothing was drawn there
    if (!self.inbox) await update($, requests, () => [])
    $.ui.invalidate('ui.render')
  }
  if (!self.inbox || self.coordinator !== self.name) return
  try {
    await showKey($, folder)
    isKeyUnsaid = false
  } catch (error) {
    if (!isKeyUnsaid) $.ui.log(`aidex-coordinator: no worker can be answered from here: ${why(error)}`)
    isKeyUnsaid = true
  }
}

/** Closed, or behind the tab of another pane. When it comes back it is drawn anew, for the lock counts from a drawing. */
async function watchPane($: EngineInterface) {
  const isShown = (await $.ui.panes()).some(pane => pane.id === PANE && pane.isShown)
  if (sighted(isShown, await $.clock.now())) $.ui.invalidate('ui.render')
}

async function readInbox($: EngineInterface, folder: string) {
  if (!known?.inbox) return
  const before = await read($, requests)
  const after = await look($, folder, before)
  if (after !== before) await update($, requests, now => merged(after, now))
}

/** The only place that opens an address, and only a web one. */
async function openUrl($: EngineInterface, url: string) {
  const href = webHref(url)
  if (href === null) return
  await launch($, ['open', href], href)
}

async function launch($: EngineInterface, argv: string[], what: string, timeoutMs = 60_000) {
  let reason = ''
  try {
    const out = await run($, argv, timeoutMs)
    if (out.exitCode !== 0) reason = lastLine(out.stderr) ?? `exit ${out.exitCode}`
  } catch (error) {
    reason = why(error)
  }
  if (reason !== '') $.ui.toast(`Could not open ${what}: ${reason}`)
}

/** `who` asked anew, once more when it fails; a worker that is suddenly of no kind counts as a failure. */
async function askAgain($: EngineInterface): Promise<any> {
  const ask = async () => {
    const answer = await panel($, ['who', await $.session.id()], 20_000)
    const isLost = known?.kind === 'worker' && answer.kind === 'none'
    return isLost ? { error: answer.reason ?? 'the kind of this session is unknown' } : answer
  }
  const first = await ask()
  return first.error === undefined ? first : ask()
}

/** To the coordinator there is now; when nobody can be told, one log line. */
async function tell($: EngineInterface, label: string, line: (self: Who) => string | null) {
  try {
    if (known !== null && known.kind !== 'worker') return
    const self = await askAgain($)
    if (self.error !== undefined) {
      $.ui.log(`aidex-coordinator: ${label} not sent: ${self.error}`)
      return
    }
    if (self.kind !== 'worker') return
    const text = line(self)
    if (text === null) return
    if (!self.coordinator) {
      $.ui.log(`aidex-coordinator: ${label} not sent: ${self.coordinatorWhy || 'no coordinator is listed'}`)
      return
    }
    const to = self.coordinatorId ? { sessionId: self.coordinatorId } : self.coordinator
    const sent = await $.session.send({ to, text: unlike(text, await $.clock.now()) })
    if (!sent.isDelivered) $.ui.log(`aidex-coordinator: ${label} not delivered: ${sent.reason}`)
  } catch (error) {
    $.ui.log(`aidex-coordinator: ${label} not sent: ${why(error)}`)
  }
}

/** Brings its window to the front, or gives it one; waking a parked one takes a while. */
async function showSession($: EngineInterface, session: string, isParked: boolean) {
  if (isParked) $.ui.toast(`Waking ${clean(session)}: its window opens in a moment`)
  await launch($, [...script($, 'window.py'), 'show', session], session, SHOW_MS)
}

/** Claude Code drops a message that repeats the one before, and its notice of that starts a turn here, also after a No. */
function unlike(text: string, now: number) {
  const isAgain = text === lastTold
  lastTold = text
  return isAgain ? `${text} (again, ${new Date(now).toTimeString().slice(0, 8)})` : text
}

const reportAs = (self: Who, event: string, body: string) => `[${self.name}] ${ownName(self.events, event)}: ${body}`

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    // Not awaited: the first prompt waits for this hook.
    void identify($)
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    void identify($)
    const first = isFirstTurn && OWNER_ORIGINS.includes(e.origin.kind) ? await takePrompt($, e.text) : null
    if (first !== null) e = { ...e, text: first }
    if (e.origin.kind === 'composer') void apart($, noteDraft($, () => NOTHING))
    const isOwner = OWNER_ORIGINS.includes(e.origin.kind) && !e.text.startsWith(PARK_WAKE) && e.command === undefined
    if (e.turnId === undefined) {
      nextIsOwner = isOwner
      const result = await next(e)
      if (result.drop !== undefined) {
        nextIsOwner = false
        promptFile = null // the file stays: nobody read it
      }
      return result
    }
    const result = await next(e)
    if (isOwner && result.drop === undefined) {
      turn.isOwner = true
      turn.opening = null
      if (turn.isReported) debt = result.text
      if (result.text.trim() !== '') pending = [...pending, result.text]
    }
    return result
  })

  on('prompt.edit', async ($, e, next) => {
    const result = await next(e)
    // Not awaited: the key does not wait for it.
    void apart($, noteDraft($, d => ({ ...d, isWritten: result.text !== '' })))
    return result
  })

  on('prompt.change', async ($, e, next) => {
    const { kind } = e.origin
    void apart($, noteDraft($, d => {
      if (e.text !== '') return { isWritten: true, isAside: d.isAside && (kind !== 'engine' || d.isWritten) } // one put aside comes back so, in an empty box
      // A text that is sent empties the box too, and prompt.submit says so; else it may have been put aside.
      return { isWritten: false, isAside: d.isAside || (kind === 'clear' && d.isWritten) }
    }))
    return next(e)
  })

  // Any failure leaves the dialog where it is, in this window: never a Yes.
  on('classic.PermissionRequest', async ($, e, next) => {
    const self = known // not asked for here: a session of no kind would ask again at each dialog
    if (self?.kind === 'coordinator') aimed('') // an Enter held down on this dialog goes on in the pane when it ends
    if (self?.kind !== 'worker' || !self.inbox) return next(e)
    const wait = begun(e)
    try {
      const beneath = await next(e)
      if (beneath.decision || beneath.block || beneath.preventContinuation) return beneath // a hook beneath has the last word
      try {
        const { kind, name, inbox } = await askAgain($) // it may have another name by now, or the switch may be off
        const decision = kind === 'worker' && inbox && typeof name === 'string' ? await waitForAnswer($, e, name, inbox, next.signal, wait) : null
        if (decision !== null) return { decision }
      } catch (error) {
        $.ui.log(`aidex-coordinator: this dialog is answered here only: ${why(error)}`)
      }
      return beneath
    } finally {
      ended(wait)
    }
  })

  // It decides nothing: what a hook beneath asks is always put to the owner, and here only its reason is kept for the pane.
  on('tool.check', async ($, e, next) => {
    const out = await next(e)
    if (known?.kind === 'worker' && known.inbox && e.tool_use_id !== undefined) checked(e.tool, e.agentId ?? '', e.input, out)
    return out
  })

  // Only the engine's own tools that ask often: a hook here turns off, for each tool that it may match, the move of a web call to the
  // background and the live output of a served one. The dialogs of the others end with their turn.
  on('tool.run', { tool: ['Bash', 'Edit', 'Write', 'NotebookEdit', 'AskUserQuestion'] }, ($, e, next) => {
    if (known?.kind === 'worker' && known.inbox) allowed(e.tool, e.agentId ?? '', e as unknown as Record<string, unknown>)
    return next(e)
  })

  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      turns++
      // The prompt starts this turn, so this turn answers for it.
      if (e.text === debt) debt = null
      // The kickoff of a successor is not a prompt of the owner's, however it got here.
      turn.isSuccessor = isFirstTurn && e.text.trim() === SUCCESSOR_KICKOFF
      turn.isResumed = false
      turn.opening = isFirstTurn ? e.text.split('\n')[0]!.trim() : null
      isFirstTurn = false
      const at = pending.indexOf(e.text)
      turn.isOwner = !turn.isSuccessor && (nextIsOwner || at >= 0)
      turn.isReported = false
      nextIsOwner = false
      if (at >= 0) pending = pending.filter((_text, i) => i !== at)
    }
    return next(e)
  })

  on('session.send', async ($, e, next) => {
    if (e.origin.kind !== 'model' || e.agentId !== undefined) return next(e)
    const self = await identify($)
    const written = self?.kind === 'worker' ? reportPattern(self.events).exec(e.text)?.[1]?.replace(/ /g, '-') : undefined
    if (self === null || written === undefined) return next(e)
    const found = await panel($, ['address', e.to, self.events[written]!], 20_000)
    const to = typeof found.to === 'string' ? found.to : e.to
    const result = await next(to === e.to ? e : { ...e, to })
    if (result.isDelivered && found.coordinator === true) {
      turn.isReported = true
      debt = null
      if (self.events[written] === 'RESUMED') turn.isResumed = true
    }
    return result
  })

  on('turn.complete', async ($, e, next) => {
    if (known?.kind === 'worker' && known.inbox) void apart($, endWaits($, e.agentId ?? ''))
    if (e.agentId === undefined) {
      if (promptFile !== null) void $.fs.remove(promptFile).catch(() => {}) // already gone, or it goes with the old ones
      promptFile = null
      const isOwed = turn.isOwner && !turn.isReported && !e.isAborted
      turn.isOwner = false
      if (turn.isSuccessor && !turn.isResumed) {
        void tell($, 'RESUMED', self => reportAs(self, 'RESUMED', 'successor started from the handoff brief'))
      }
      turn.isSuccessor = false
      // The first prompt of a worker that was opened starts with its name alone (open_worker.py): the coordinator wrote it, not the owner.
      const { opening } = turn
      const owe = () =>
        tell($, 'OWNER-TURN', self => (opening === self.name ? null : reportAs(self, 'OWNER-TURN', summary(e.answer))))
      if (isOwed) void owe()
      // Whether that prompt went into this turn or starts the next one shows only when the next one starts.
      else if (debt !== null && !e.isAborted) {
        const owed = debt
        $.clock.after(NEXT_TURN_MS, () => {
          if (debt !== owed) return
          debt = null
          void owe()
        })
      } else debt = null
      void apart($, identify($).then(self => (self?.kind === 'coordinator' ? refreshSessions($) : undefined)))
      const inbox = known?.kind === 'worker' ? known.inbox : ''
      const ended = turns
      if (inbox) $.clock.after(CONNECT_MS, () => void apart($, connect($, inbox, () => turns === ended, async () => (await askAgain($)).inbox === inbox)))
    }
    return next(e)
  })

  on('session.receive', async ($, e, next) => {
    const isPeer = e.origin.kind === 'peer' || e.origin.kind === 'peer-send-message'
    if (isPeer && e.agentId === undefined) {
      const now = await $.clock.now()
      const self = known
      if (self === null) {
        early.push({ text: e.text, at: now })
        void identify($)
      } else if (self.kind === 'coordinator') {
        await update($, board, (b: Board) => applyReport(b, e.text, self.events, now))
        // Not awaited: the message does not wait for the tab marks.
        void redraw($).catch(error => $.ui.log(`aidex-coordinator: ${why(error)}`))
      }
    }
    return next(e)
  })

  on('command.run', ($, e, next) => {
    // Not every command that the owner sends is a prompt.
    if (e.origin.kind === 'composer') void apart($, noteDraft($, () => NOTHING))
    return next(e)
  })

  on('ui.press', { plugin: '*' }, async ($, e, next) => {
    if (known?.kind === 'coordinator' && known.inbox && !e.element.startsWith('inbox:')) pressedElsewhere(await $.clock.now())
    return next(e)
  })

  on('ui.focus', { requestId: PANE }, ($, e, next) => {
    if (e.origin.kind === 'person') aimed(e.element)
    return next(e)
  })

  on('ui.key', { requestId: PANE }, async ($, e, next) => {
    if (e.action === 'abovePrompt:press' || e.key === 'return' || e.key === 'space') {
      keyed()
      keyed(await $.clock.now())
    }
    return next(e)
  })

  on('ui.close', { id: PANE }, ($, e, next) => {
    forget()
    return next(e)
  })

  on('command.run', { command: 'waiting' }, async ($, e, next) => {
    if (known?.kind !== 'coordinator') return next(e)
    const arg = e.args.trim()
    if (arg === 'refresh') {
      await Promise.all([refreshSessions($), refreshDay($), ...(known.status ? [refreshStatus($)] : [])])
      return { text: 'Refreshed.' }
    }
    if (arg === 'help') return { text: help(known) }
    if (arg !== '') return { text: 'Usage: /waiting [refresh|help]' }
    if ((await $.ui.panes()).some(pane => pane.id === PANE)) {
      await $.ui.close({ id: PANE })
      forget() // the hook below does not hear a call of this same plugin
      return { text: 'Pane closed.' }
    }
    await $.ui.open({ id: PANE, title: TITLE, columns: COLUMNS })
    await redraw($)
    return { text: 'Pane opened.' }
  })

  // Our own tools answer at tool.run, once the call is allowed: at tool.call a guard of the organization's may refuse what they run.
  on('tool.run', { tool: `${TOOL}set_rows` }, async ($, e) => {
    const now = await $.clock.now()
    let out = { error: 'not applied' } as ReturnType<typeof applyRows>
    await update($, board, (b: Board) => {
      out = applyRows(b, (e as { rows?: unknown }).rows, now)
      return 'error' in out ? b : out.board
    })
    if ('error' in out) return { deny: out.error }
    await redraw($)
    return { result: out.text }
  })

  on('tool.run', { tool: `${TOOL}add_todo` }, async ($, e) => {
    const { text, check } = e as { text?: unknown; check?: { kind?: unknown; arg?: unknown } }
    if (typeof text !== 'string' || text.trim() === '') return { deny: 'text must be a non-empty string' }
    if (check != null && (typeof check.kind !== 'string' || typeof check.arg !== 'string')) return { deny: 'check must be {kind, arg}' }
    const todo = JSON.stringify({ text, session: known?.name, ...(check == null ? {} : { check }) })
    const out = await panel($, ['todo', 'add', todo], 300_000)
    if (out.error !== undefined) return { deny: out.error }
    await refreshDay($)
    return { result: JSON.stringify(out) }
  })

  on('tool.run', { tool: `${TOOL}close_todo` }, async ($, e) => {
    const { id, by } = e as { id?: unknown; by?: unknown }
    if (!(Number.isInteger(id) && (id as number) >= 1) && !(typeof id === 'string' && id !== '')) return { deny: 'id is missing' }
    if (by != null && by !== 'owner') return { deny: "by must be 'owner' when given" }
    const out = await panel($, ['todo', 'close', JSON.stringify({ id, by: by ?? known?.name })], 300_000)
    if (out.error !== undefined) return { deny: out.error }
    await refreshDay($)
    return { result: JSON.stringify(out) }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Input } = $.ui.resolve(e)
    const b = await read($, board)
    const missed = await read($, unreached)
    const now = await $.clock.now()
    const v = view(b, now)
    const seen = new Set<string>()
    const keyOf = (base: string, i: number) => {
      let key = base
      for (let n = i; seen.has(key); n++) key = `${base}:${n}`
      seen.add(key)
      return key
    }
    const numbers = new Map(v.entries.map((entry, i) => [entry, i + 1]))
    const numberColumns = String(v.entries.length).length + 2
    const numbered = (entry: Entry) =>
      numbers.has(entry) && (
        <Box width={numberColumns} flexShrink={0}>
          <Text dimColor>{`${numbers.get(entry)}`}</Text>
        </Box>
      )
    const lines = (entry: Entry) => (
      <Box>
        {numbered(entry)}
        <Text color={COLORS[entry.kind]}>{'▌ '}</Text>
        <Box flexDirection="column" flexGrow={1} flexShrink={1}>
          <Box justifyContent="space-between">
            <Box flexShrink={1}>
              <Text bold>{entry.title}</Text>
            </Box>
            <Box flexShrink={0} marginLeft={2}>
              <Text dimColor>{age(entry.at, now)}</Text>
            </Box>
          </Box>
          {entry.badge !== null && <Text color={COLORS[entry.kind]}>{entry.badge.toUpperCase()}</Text>}
          {entry.parts.map(part => (
            <Text>{part.label === null ? part.text : `${part.label}: ${part.text}`}</Text>
          ))}
        </Box>
      </Box>
    )
    const show = (name: string, isParked: boolean) => showSession($, name, isParked)
    const press = (entry: Entry) => show(entry.session!, entry.isParked)
    const row = (entry: Entry, i: number) => {
      const { session, url } = entry
      return (
        <Box flexDirection="column" marginBottom={1}>
          {session !== null ? (
            <Button
              key={keyOf(`open:${clean(session)}`, i)}
              label={entry.title}
              plain
              onPress={() => press(entry)}
            >
              {lines(entry)}
            </Button>
          ) : (
            <Box paddingLeft={1}>{lines(entry)}</Box>
          )}
          {url !== null && (
            <Box paddingLeft={numbers.has(entry) ? 3 + numberColumns : 3}>
              <Button key={keyOf(`link:${url}`, i)} label={url} plain onPress={() => openUrl($, url)} />
            </Box>
          )}
        </Box>
      )
    }
    /** A row of a class of the day command: its number and text press to the session's window, without one to its link. */
    const classRow = (entry: Entry, i: number) => {
      const { session, url, since, minutes } = entry
      const meta = [since === null ? null : `Waiting ${since}`, minutes === null ? null : `about ${minutes} min`]
        .filter(p => p !== null)
        .join(' · ')
      const body = (
        <Box>
          {numbered(entry)}
          <Box flexDirection="column" flexGrow={1} flexShrink={1}>
            <Text>{entry.title}</Text>
            {entry.note !== null && <Text color="warning">{entry.note}</Text>}
            {meta !== '' && <Text dimColor>{meta}</Text>}
          </Box>
        </Box>
      )
      return (
        <Box flexDirection="column">
          {session !== null ? (
            <Button key={keyOf(`open:${clean(session)}`, i)} label={entry.title} plain onPress={() => press(entry)}>
              {body}
            </Button>
          ) : url !== null ? (
            <Button key={keyOf(`go:${url}`, i)} label={entry.title} plain onPress={() => openUrl($, url)}>
              {body}
            </Button>
          ) : (
            <Box paddingLeft={1}>{body}</Box>
          )}
          {url !== null && (
            <Box paddingLeft={1 + numberColumns}>
              <Button key={keyOf(`link:${url}`, i)} plain onPress={() => openUrl($, url)}>
                <Text color="suggestion">{linkLabel(url)}</Text>
              </Button>
            </Box>
          )}
        </Box>
      )
    }
    /** A rule with `head` at its left, to the width of the body. */
    const ruled = (head: string) => head + '─'.repeat(Math.max(0, e.props.bodyColumns - 2 - head.length))
    const section = (kind: Kind, title: string, entries: Entry[]) => (
      <Box flexDirection="column">
        <Text bold color={COLORS[kind]} wrap="truncate-end">
          {ruled(` ${title.toUpperCase()}  ${entries.length}  `)}
        </Text>
        {entries.map(row)}
      </Box>
    )
    const lastClass = v.sections.filter(s => s.kind === 'app').length - 1
    const dayClass = (s: Section, i: number) => (
      <Box flexDirection="column" marginTop={1} marginBottom={i === lastClass ? 1 : 0}>
        <Text bold color="success">{` ${[s.title, s.gloss].filter(p => p !== null && p !== '').join(' · ')}`}</Text>
        {s.entries.map(classRow)}
      </Box>
    )
    const goingRow = (p: Progress, i: number, group: Going) => {
      const { color } = GOING[group]
      return (
        <Box flexDirection="column" marginBottom={1}>
          <Button key={keyOf(`open:${clean(p.name)}`, i)} label={clean(p.name)} plain onPress={() => show(p.name, p.isParked)}>
            <Box>
              <Text color={color}>{'▌ '}</Text>
              <Box flexDirection="column" flexGrow={1} flexShrink={1}>
                <Box justifyContent="space-between">
                  <Box flexShrink={1}>
                    <Text bold>{clean(p.name)}</Text>
                  </Box>
                  <Box flexShrink={0} marginLeft={2}>
                    <Text dimColor>{age(p.at, now)}</Text>
                  </Box>
                </Box>
                {p.isDone && (p.open !== null && !p.isParked
                  ? <Text color="warning">{`STILL OPEN: ${p.open}`}</Text>
                  : p.open === null && <Text color="success">{p.isParked ? 'FINISHED, WAITS FOR NOTHING' : 'CAN BE CLOSED'}</Text>)}
                <Text>{p.text}</Text>
                {p.missing !== null && <Text dimColor>{`${group === 'parked' ? 'Waits for' : 'Missing'}: ${p.missing}`}</Text>}
              </Box>
            </Box>
          </Button>
        </Box>
      )
    }
    const valueColumns = Math.max(1, e.props.bodyColumns - 3 - LABEL_COLUMNS)
    const painted = (item: StatusItem) =>
      item.color === 'dim' ? <Text dimColor>{item.text}</Text> : <Text color={item.color ?? undefined}>{item.text}</Text>
    const footer = ({ title, at, rows, error }: Status) => (
      <Box flexDirection="column" marginTop={1}>
        <Text color="subtle" wrap="truncate-end">
          {ruled(` ─ ${title} `)}
        </Text>
        <Box flexDirection="column" paddingLeft={1}>
          {error !== null && (
            <Text dimColor wrap="truncate-end">
              {error}
            </Text>
          )}
          {rows.map(r => (
            <Box>
              <Box width={LABEL_COLUMNS} flexShrink={0}>
                <Text bold>{clean(r.label, LABEL_COLUMNS - 1)}</Text>
              </Box>
              <Box flexDirection="column" flexGrow={1} flexShrink={1}>
                {wrapItems(r.items, valueColumns).map(line => (
                  <Text>{line.flatMap((item, i) => (i === 0 ? [painted(item)] : [' · ', painted(item)]))}</Text>
                ))}
              </Box>
            </Box>
          ))}
        </Box>
        {at !== null && (
          <Box justifyContent="flex-end">
            <Text {...(now - at > DAY_STALE_MS ? { color: 'warning' } : { dimColor: true })}>
              {`data ${Math.max(0, Math.floor((now - at) / 60_000))} min old`}
            </Text>
          </Box>
        )}
      </Box>
    )
    // Fixed at the top, over a board that scrolls by itself: the engine moves its window with no drawing that says so, and here it has nothing
    // to move. A request has a place only if it fits whole; inline none has one, for there the frame grows with the board. The words are there
    // always, on the first line: a worker asks for them when nothing waits any more, and no text of others may stand in for them.
    const asked = known?.inbox ? await read($, requests) : []
    const { offset, bodyRows } = e.props.scroll
    const room = e.props.placement === 'inline' ? 0 : bodyRows - BOARD_ROWS
    const isAtTop = e.surface === 'terminal' || offset === 0 // the others scroll the whole tree
    let top = 2
    const unplaced: string[] = []
    const inboxColumns = e.props.bodyColumns - 3
    const inbox = asked.flatMap(({ raw, end }) => {
      const rowsLeft = room - top - 1
      const first = draw(raw, publicKeyOf(), inboxColumns, rowsLeft)
      const { given, screen } = givenTo(first?.id ?? '')
      const r = given.length > 0 ? draw(raw, publicKeyOf(), inboxColumns, rowsLeft, given) : first
      if (r === null) return []
      if (r.height > room - top) {
        drawnField(e.surface, r.id, false)
        if (end === '') unplaced.push(`${r.title}, ${r.lines.length} lines: answer it in its window.`)
        return []
      }
      top += r.height
      const isOpen = isAtTop && end === ''
      drawnField(e.surface, r.id, isOpen && r.takesWords)
      return [{ ...r, end, given, screen, field: fieldOf(e.surface, r.id), rowsLeft, choices: isOpen ? r.choices : [], takesWords: isOpen && r.takesWords }]
    })
    if (known?.inbox) placed(e.surface, inbox.map(r => r.id), JSON.stringify([e.props.placement, isAtTop, bodyRows, e.props.bodyColumns, inbox.map(sightOf)]), now)
    const NOT_COUNTED = 'This press did not count: the pane had just changed, a key was held down, an answer was on its way, or Enter fell on a button that you had not gone to. Look at it, wait three seconds and press again: a click, or Tab or the arrows to the button and Enter.'
    const keep = async (r: (typeof inbox)[number], next: Given | 'back' | 'nothing', element: string | null, whyNot = '') => {
      const isFit = typeof next === 'string' || draw(r.raw, publicKeyOf(), inboxColumns, r.rowsLeft, [...r.given, next])?.choices.length !== 0
      const did = await give($, e.surface, r.id, r.given, isFit ? next : 'nothing', element)
      if (did === 'early') $.ui.toast(NOT_COUNTED)
      else if (did === 'kept') $.ui.invalidate('ui.render')
      else if (!isFit) $.ui.toast('With this answer the request does not fit whole here: make the pane taller, write less, or answer it in its window.')
      else if (whyNot !== '') $.ui.toast(whyNot)
    }
    const settle = async (r: (typeof inbox)[number], { send, said }: Extract<Choice, { send: string }>, element: string) => {
      const folder = known?.inbox
      if (!folder) return
      const isOn = async () => {
        const self = await askAgain($)
        return self.kind === 'coordinator' && self.inbox === folder
      }
      // What was chosen or written before is drawn whole over its button, and it is his: only a press that sends at once asks for more.
      const isAtOnce = e.surface === 'terminal' && e.props.isFocused && r.given.length === 0
      const did = await answer($, folder, e.surface, r.id, r.raw, send, r.given, element, isAtOnce, isOn)
      if (did === 'early') $.ui.toast(isAtOnce ? 'This press did not count. The keyboard is in this pane, and a click cannot be told from an Enter: press Esc and click again, or go to the button with Tab or the arrows and press Enter.' : NOT_COUNTED)
      else if (did === 'off') $.ui.toast('Answers from here were switched off, or the switch cannot be read: answer it in its window.')
      else {
        const at = await $.clock.now()
        await update($, requests, all => all.map(a => (a.raw === r.raw ? { ...a, end: `Sent: ${said}`, endedAt: at } : a)))
        if (send !== NO) return
        await update($, board, (b: Board) => applyNo(b, r.raw, at))
        await remember($)
        $.clock.after(STOP_MS + 1_000, () => void apart($, refreshSessions($)))
      }
    }
    const pressed = (r: (typeof inbox)[number], c: Choice, element: string) => {
      if (r.takesWords && isTyping(e.surface, r.id)) return keep(r, 'nothing', element, 'There are words in the field that no Enter kept: press Enter there to answer with them, or take them out, and press again.')
      return 'send' in c ? settle(r, c, element) : keep(r, 'give' in c ? c.give : 'back', element)
    }
    const typed = async (r: (typeof inbox)[number], text: string) => {
      const words = text.trim()
      typing(e.surface, r.id, r.screen, text)
      await (isWords(words) ? keep(r, { words }, null) : keep(r, 'nothing', null, words === '' ? '' : 'These words are too many for here: write less, or answer it in its window.'))
      if (!isTyping(e.surface, r.id)) return // kept, or nothing was there
      refill(e.surface, r.id)
      $.ui.invalidate('ui.render')
    }
    const hasTitle = inbox.length + unplaced.length > 0
    const inboxRows = known?.inbox && (
      <Box flexDirection="column">
        <Text dimColor wrap="truncate-end">{`This coordinator: ${shownWords()}`}</Text>
        {hasTitle && (
          <Text bold color="warning" wrap="truncate-end">{ruled(` YOUR ANSWER IS NEEDED  ${asked.filter(a => a.end === '').length}  ${unplaced.length > 0 ? `${unplaced.length} only in their windows  ` : ''}`)}</Text>
        )}
        {inbox.map(r => (
          <Box flexDirection="column" marginBottom={1} paddingLeft={1}>
            {(r.end === '' ? r.lines : Array.from({ length: r.height - 1 }, (_, i) => (i === 0 ? r.end : ' '))).map(line => (
              <Text wrap="truncate-end" dimColor={r.end !== ''}>{line}</Text>
            ))}
            {r.choices.length > 0 && (
              <Box gap={r.isRow ? 1 : 0} flexDirection={r.isRow ? 'row' : 'column'}>
                {r.choices.map((c, i) => {
                  const key = `inbox:${r.id}:${r.isRow ? c.label : `${r.screen}:${i}`}` // by its place: an option may be called as a button of ours
                  return <Button key={key} label={c.label} onPress={() => pressed(r, c, key)} />
                })}
              </Box>
            )}
            {r.takesWords && (
              <Input key={`inbox:${r.id}:${r.screen}:words${r.field.nth === 0 ? '' : r.field.nth}`} value={r.field.held} rows={WORDS_ROWS} placeholder="Or in your own words, then Enter" onInput={text => typing(e.surface, r.id, r.screen, text)} onSubmit={text => typed(r, text)} />
            )}
            {r.choices.length === 0 && r.end === '' && (
              <Box height={r.height - 1 - r.lines.length}>
                <Text color="warning" wrap="truncate-end">
                  {r.key === publicKeyOf() ? isAtTop ? 'No buttons for this one: answer it in its window.' : 'Scroll to the top to answer it.' : 'Not connected: answer it in its window.'}
                </Text>
              </Box>
            )}
          </Box>
        ))}
      </Box>
    )
    const { working, waiting, parked, idle } = v.counts
    // Inline, the frame fits the tree: there is no foot to push the block to.
    const height = b.status !== null && e.props.placement !== 'inline' ? e.props.scroll.bodyRows : undefined

    const rest = (minHeight: number | undefined, paddingX: 0 | 1) => (
      <Box flexDirection="column" paddingX={paddingX} minHeight={minHeight}>
        {unplaced.map(line => (
          <Text color="warning" wrap="truncate-end">{line}</Text>
        ))}
        <Box flexDirection="column" paddingLeft={1}>
          {[...v.notices, ...missed].map(notice => (
            <Text color="warning">{notice}</Text>
          ))}
        </Box>
        {v.now !== null && (
          <Box marginBottom={lastClass < 0 ? 1 : 0}>
            <Text bold color="success" wrap="truncate-end">
              {ruled(` ${v.now} `)}
            </Text>
          </Box>
        )}
        {v.sections.map((s, i) => (s.kind === 'app' ? dayClass(s, i) : section(s.kind, s.title, s.entries)))}
        {v.blocked.length > 0 && section('blocked', 'Blocked', v.blocked)}
        {v.closed.length > 0 && section('closed', 'Left open by closed sessions', v.closed)}
        {v.results.length > 0 && section('result', 'Written while you were away', v.results)}
        {known?.rows && v.going.map(({ group, rows }) => (
          <Box flexDirection="column">
            <Text bold color={GOING[group].color} wrap="truncate-end">
              {ruled(` ${GOING[group].title.toUpperCase()}  ${rows.length}  `)}
            </Text>
            {rows.map((p, i) => goingRow(p, i, group))}
          </Box>
        ))}
        <Box flexDirection="column" paddingLeft={1}>
          {v.lines.map(line => (
            <Text>{line}</Text>
          ))}
          {v.empty !== null && <Text>{v.empty}</Text>}
          {v.detached.length > 0 && <Text color="warning">{`NO WINDOW: ${v.detached.map(n => clean(n)).join(', ')}`}</Text>}
          {known?.rows && (b.day?.waiting ?? 0) > 0 && <Text dimColor>{`waiting on others in the day list ${b.day!.waiting}`}</Text>}
          {!known?.rows && <Text dimColor>{`working ${working} · waiting on others ${waiting} · parked ${parked} · idle ${idle}`}</Text>}
        </Box>
        {b.status !== null && <Box flexGrow={1} />}
        {b.status !== null && footer(b.status)}
      </Box>
    )
    if (!known?.inbox) return rest(height, 1)
    const fixed = hasTitle ? top : 1
    return (
      <Box flexDirection="column" paddingX={1}>
        {inboxRows}
        <Box flexDirection="column" overflowY="scroll">
          {rest(height === undefined ? undefined : Math.max(0, height - fixed), 0)}
        </Box>
      </Box>
    )
  })
}
