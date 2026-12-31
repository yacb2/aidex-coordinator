// What the pane holds and what it shows of it. No call on `$` here.
import type { Board, DayView, Held, Item, Kept, Line, LineGroup, Listed, Marks, StatusColor, StatusItem } from '../../types'
import { clean, shorten, webHref } from './text'

export const EMPTY: Board = {
  held: {}, marks: {}, lines: {}, stopped: [], sessions: [], known: [], detached: [], missed: [], leftOut: [], sweptAt: null, sweepError: null, day: null, dayError: null, status: null,
}
export const LINE_GROUPS: LineGroup[] = ['NEEDS_YOU', 'WORKING', 'WAITING_ON_OTHERS', 'IDLE', 'PARKED']

/** What only this pane knows: the sweep reads all the rest again. */
export const keptOf = ({ held, marks, lines, known, stopped }: Board): Kept => ({ held, marks, lines, known, ...(stopped.length > 0 ? { stopped } : {}) })

/** A board that no sweep has filled is of a new process: it starts from what the last one kept. One that a reload of the plugin left is newer. */
export function restore(board: Board, kept: Kept | null): Board {
  // With names it was restored already: what was taken away since must not come back.
  if (board.sweptAt !== null || board.known.length > 0 || kept === null) return board
  const marks = { ...kept.marks }
  for (const [name, own] of Object.entries(board.marks)) marks[name] = { ...marks[name], ...own }
  const held = Object.entries(kept.held).filter(([, h]) => h.at > (marks[h.name]?.[classOf(h.kind)] ?? -1))
  return { ...board, held: { ...Object.fromEntries(held), ...board.held }, marks, lines: { ...kept.lines, ...board.lines }, known: kept.known, stopped: [...(kept.stopped ?? []), ...board.stopped] }
}

const said = (text: unknown) => clean(typeof text === 'string' ? shorten(text) : text)

export const DAY_STALE_MS = 10 * 60_000
const SWEEP_STALE_MS = 2 * 60_000
const RESULT_MS = 24 * 60 * 60_000
const HEARD_LATE_MS = 2 * 60_000 // a question has the time of the transcript, or that of the message that brought it
const QUESTIONS = ['NEEDS-OWNER', 'PAGE-READY'] // the owner's
const BLOCKS = ['BLOCKED', 'NEEDS-TOOL'] // the coordinator's
const ENVELOPE = /<cross-session-message\b((?:"[^"]*"|[^">])*)>([\s\S]*?)<\/cross-session-message>/g
const INTRO = /^\s*(?:Another Claude session sent a message[^\n]*\n\s*)?<cross-session-message\b/
const REPORT = /^(?:\[[^\]\n]+\] )?\[([^\]\n]+)\] ([A-Z]+(?:[- ][A-Z]+)*):[ \t]*(.*)$/
const SUFFIX = /^(.*) \((\d+)\)$/

function parts(name: string): { base: string; n: number } {
  const m = SUFFIX.exec(name)
  return m ? { base: m[1]!, n: Number(m[2]) } : { base: name, n: 0 }
}

/** (sender, event, body) of each message that starts with a report: one quoted further down is not one. */
function reportsIn(text: string, events: Record<string, string>) {
  const messages = INTRO.test(text)
    ? [...text.matchAll(ENVELOPE)].map(m => ({ from: /\bfrom-name="([^"]*)"/.exec(m[1]!)?.[1], body: m[2]! }))
    : [{ from: undefined, body: text }]
  return messages.flatMap(({ from, body }) => {
    const lines = body.trim().split('\n')
    if (!REPORT.test(lines[0]!)) return []
    return lines.flatMap(line => {
      const m = REPORT.exec(line)
      const written = m?.[2]!.replace(/ /g, '-')
      if (!m || written === undefined || !(written in events)) return []
      return [{ name: (from || m[1]!).trim(), event: events[written]!, body: m[3]! }]
    })
  })
}

/** The same session before a handoff: the same name with a lower number. */
function olderOf(names: string[], name: string): string | undefined {
  const me = parts(name)
  return names
    .filter(other => parts(other).base === me.base && parts(other).n < me.n)
    .sort((a, b) => parts(b).n - parts(a).n)[0]
}

/** It was listed, and a list that was read whole no longer has it. */
const isGone = (board: Board, name: string): boolean =>
  board.sweepError === null && board.missed.length === 0 && board.known.includes(name) && !board.sessions.some(s => s.name === name)

// The pane is a union of items, and each goes only by its own settling:
//   line of NEEDS_YOU    the owner writing there, a later set_rows for that session
//   question, per kind   POSTED, DONE, the owner writing there, a later set_rows other than NEEDS_YOU
//   block                UPDATE, POSTED, DONE, a later set_rows other than NEEDS_YOU
//   note of the tracker  as a question; a handoff moves none
//   maybe                any later set_rows, the owner writing there, a newer list of the day app that names the session
//   dialog, park error   the sweep no longer shows them
// A session is one row: the line of the coordinator stands for what was asked before it, which is kept and not drawn.
// What a closed session left open is still shown, apart and out of the count.

const classOf = (kind: Held['kind']) => (kind === 'block' ? 'block' : 'question')
const isOpening = (h: { openedAt?: number | null }, at: number) => h.openedAt !== undefined && at <= (h.openedAt ?? at)
const keyOf = (h: Held) => JSON.stringify([h.name, h.kind, h.id])

/** Takes away what was asked up to `at`; a mark stops the sweep from bringing it back. With an `id`, of that one session only. */
function settle(board: Board, name: string, classes: (keyof Marks)[], at: number, id?: string, isOwner = false): Board {
  const marks = { ...board.marks[name] }
  if (id === undefined) for (const c of classes) marks[c] = Math.max(at, marks[c] ?? at)
  const held = Object.fromEntries(Object.entries(board.held).filter(([, h]) =>
    !(h.name === name && classes.includes(classOf(h.kind)) && h.at <= at && !(isOwner && isOpening(h, at)) && (id === undefined || h.id === id))))
  return { ...board, held, marks: { ...board.marks, [name]: marks } }
}

const keep = (board: Board, item: Held): Board =>
  (board.held[keyOf(item)]?.at ?? -1) >= item.at ? board : { ...board, held: { ...board.held, [keyOf(item)]: item } }

const fromSweep = (board: Board, item: Held): Board =>
  item.at <= (board.marks[item.name]?.[classOf(item.kind)] ?? -1) ? board : keep(board, item)

/** Whether a line of the coordinator stands for what was asked: it is no older, and one that a
 *  handoff brought stands only for what came in that same move and was under it before. */
const covers = (line: Line, asked: { at: number | null; movedAt?: number; isBeside?: boolean }) =>
  line.text !== '' && asked.at !== null && asked.at <= line.at &&
  (line.movedAt === undefined ? (asked.movedAt ?? 0) <= line.at : asked.movedAt === line.movedAt && !asked.isBeside)

/** What is open of a session goes to its successor, unless that one holds something of its kind: then it stays, and none is lost.
 *  The old name's transcript still has what went, so it is settled there. */
function move(board: Board, from: string, to: string, now: number): Board {
  let out = board
  const brought = board.lines[from]
  // Newest first: of two copies of one question, the later is the one that goes.
  for (const h of Object.values(board.held).filter(h => h.name === from).sort((x, y) => y.at - x.at)) {
    if (Object.values(out.held).some(o => o.name === to && o.kind === h.kind)) continue
    // With its copy: heard by the name and read in one of two sessions with that name, it is one.
    const others = Object.entries(out.held).filter(([, o]) => !(o.name === from && o.kind === h.kind && o.text === h.text))
    out = { ...settle(out, from, [classOf(h.kind)], now), held: Object.fromEntries(others) }
    out = keep(out, { ...h, name: to, id: '', openedAt: null, movedAt: now, isBeside: brought !== undefined && !covers(brought, h) })
  }
  if (out.lines[from] === undefined) return out
  const { [from]: line, ...lines } = out.lines
  const own = lines[to]
  // A line that is only counted takes no question of the coordinator's away.
  const isKept = own !== undefined && (own.at >= line!.at || (own.group === 'NEEDS_YOU' && line!.group !== 'NEEDS_YOU'))
  if (isKept) return { ...out, lines }
  // What the successor held before is not under the line that comes now, also when both came at the same time.
  const held = Object.entries(out.held).map(([k, h]) => [k, h.name === to && board.held[k] === h ? { ...h, isBeside: true } : h])
  return { ...out, held: Object.fromEntries(held), lines: { ...lines, [to]: { ...line!, openedAt: null, movedAt: now } } }
}

export function applyReport(board: Board, text: string, events: Record<string, string>, now: number): Board {
  let out = board
  for (const { name, event, body } of reportsIn(text, events)) {
    const asked = (kind: Held['kind']) => keep(out, { name, kind, id: '', text: said(body), at: now })
    if (QUESTIONS.includes(event)) out = asked(event as Held['kind'])
    else if (BLOCKS.includes(event)) out = asked('block')
    else if (event === 'POSTED' || event === 'DONE') out = settle(out, name, ['question', 'note', 'block'], now)
    else if (event === 'UPDATE') out = settle(out, name, ['block'], now)
    else if (event === 'HANDOFF') {
      const target = /->\s*(.+? \(\d+\))/.exec(body)?.[1]
      if (target !== undefined) out = move(out, name, target, now)
    } else if (event === 'RESUMED') {
      const older = olderOf([...Object.values(out.held).map(h => h.name), ...Object.keys(out.lines)], name)
      if (older !== undefined) out = move(out, older, name, now)
    }
  }
  return out
}

export const STOP_MS = 5_000 // a No is heard there within a second: a sweep that began sooner may still show the dialog

/** The owner said No in the pane, and the turn of that session stops with nothing said. The answer to a question stops nothing. */
export function applyNo(board: Board, raw: string, now: number): Board {
  const { session, name, tool, input } = JSON.parse(raw) as { session: string; name: string; tool: string; input: Record<string, unknown> }
  if (tool === 'AskUserQuestion') return board
  // The caller chooses the order of the fields, and a description may stand before the command.
  const first = [input.command, input.file_path, input.notebook_path, input.url, ...Object.values(input)].find(v => typeof v === 'string')
  const what = said(first === undefined ? tool : `${tool}: ${first}`)
  return { ...board, stopped: [...board.stopped.filter(s => s.id !== session), { name, id: session, what, at: now, isSeen: false }] }
}

/** Whether it still stands where the No left it: a turn that came after leaves words, a report or a park, or is under way. */
const isAtRest = (s: Listed, at: number) =>
  s.status !== 'busy' && s.status !== 'waiting' && !isParked(s) && Math.max(s.ownerAt ?? 0, s.textAt ?? 0, s.report?.at ?? 0) <= at

export function applySweep(board: Board, answer: unknown, now: number, startedAt = now): Board {
  const sweep = answer as { error?: unknown; sessions?: unknown; detached?: unknown; unreadable?: unknown; leftOut?: unknown } | null
  if (!Array.isArray(sweep?.sessions)) return { ...board, sweepError: clean(sweep?.error) || 'no answer' }
  const sessions = sweep.sessions as Listed[]
  const isWhole = !Array.isArray(sweep.unreadable) || sweep.unreadable.length === 0
  const given = Array.isArray(sweep.leftOut) ? (sweep.leftOut as string[]) : []
  const ended = board.leftOut.filter(name => !given.includes(name) && !sessions.some(s => s.name === name))
  const leftOut = isWhole ? given : [...given, ...ended]
  let out: Board = {
    // One that was left out and ended leaves nothing open: what was answered there was never read.
    ...(isWhole ? withoutNames(board, new Set(ended)) : board),
    sessions,
    leftOut,
    known: [...new Set([...board.known, ...sessions.map(s => s.name)])].filter(name => !isWhole || !ended.includes(name)),
    detached: Array.isArray(sweep.detached) ? (sweep.detached as string[]) : [],
    missed: Array.isArray(sweep.unreadable) ? (sweep.unreadable as number[]) : [],
    stopped: board.stopped.flatMap(stop => {
      if (startedAt < stop.at + STOP_MS) return [stop]
      const s = sessions.find(s => s.id === stop.id)
      if (s === undefined) return isWhole ? [] : [stop]
      const since = stop.since ?? s.updatedAt // of its status: another one later is a turn that no sweep saw
      return isAtRest(s, stop.at) && s.updatedAt === since ? [{ ...stop, name: s.name, isSeen: true, ...(since == null ? {} : { since }) }] : []
    }),
    sweptAt: now,
    sweepError: null,
  }
  for (const s of sessions) {
    const only = sessions.filter(other => other.name === s.name).length > 1 ? (s.id ?? '') : undefined
    const id = only ?? ''
    if (s.ownerAt != null) {
      out = settle(out, s.name, ['question', 'note'], s.ownerAt, only, true)
      const opened = Object.entries(out.held).map(([k, h]) => [k, h.name === s.name && h.openedAt === null ? { ...h, openedAt: s.ownerAt } : h])
      out = { ...out, held: Object.fromEntries(opened) }
      const line = out.lines[s.name]
      if (only === undefined && line !== undefined) {
        const { [s.name]: _line, ...lines } = out.lines
        const isAnswered = line.group === 'NEEDS_YOU' && line.at <= s.ownerAt && !isOpening(line, s.ownerAt)
        out = { ...out, lines: isAnswered ? lines : { ...lines, [s.name]: line.openedAt === null ? { ...line, openedAt: s.ownerAt } : line } }
      }
    }
    const last = s.report
    const isClosing = last?.event === 'POSTED' || last?.event === 'DONE'
    if (last?.at != null && isClosing) out = settle(out, s.name, ['question', 'note', 'block'], last.at, only)
    if (last?.at != null && last.event === 'UPDATE') out = settle(out, s.name, ['block'], last.at, only)
    for (const q of s.questions) {
      out = fromSweep(out, { name: s.name, kind: q.event as Held['kind'], id, text: said(q.body), at: q.at ?? 0 })
    }
    for (const a of s.asks.filter(a => a.group === 'blocked')) {
      out = fromSweep(out, { name: s.name, kind: 'block', id, text: said(a.text), at: a.at ?? 0 })
    }
  }
  return out
}

const TRACKER = 'tracker' // as day.py calls it, which puts its lines in quotes

function unquoted(text: unknown): string {
  try {
    return said(JSON.parse(String(text)))
  } catch {
    return said(text)
  }
}

const str = (v: unknown): string | null => clean(v) || null

/** The `classes` of a day command, in its order; the class `waiting` waits on others and is only counted. */
function appView(app: any): DayView {
  const items: Item[] = []
  let waiting = 0
  let unread = 0
  for (const c of app.classes) {
    const given: any[] = Array.isArray(c?.rows) ? c.rows : []
    const rows = given.filter(r => typeof r?.text === 'string')
    unread += given.length - rows.length + (c?.rows !== undefined && !Array.isArray(c.rows) ? 1 : 0)
    if (c?.id === 'waiting') {
      waiting += rows.length
      continue
    }
    for (const r of rows) {
      const session = typeof r.session === 'string' && r.session !== '' ? r.session : null
      items.push({
        text: clean(r.text),
        label: str(c.label) ?? str(c.id),
        gloss: str(c.gloss),
        named: [r.session, r.where].filter((n): n is string => typeof n === 'string'),
        session,
        url: webHref(r.url),
        at: null,
        note: str(r.note),
        asked: Number.isFinite(r.asked) ? r.asked : typeof r.asked === 'string' && !Number.isNaN(Date.parse(r.asked)) ? Date.parse(r.asked) : null,
        since: str(r.since),
        minutes: typeof r.minutes === 'number' ? r.minutes : null,
      })
    }
  }
  const at = typeof app.at === 'string' ? Date.parse(app.at) : NaN
  const notice = app.count === null ? str(app.line) : null
  return { isApp: true, items, waiting, unread, lines: [], unavailable: [], at: Number.isNaN(at) ? null : at, notice }
}

export function applyDay(board: Board, answer: unknown): Board {
  const day = answer as { error?: unknown; app?: any; rows?: unknown; unavailable?: unknown; lines?: unknown } | null
  const empty: DayView = { isApp: false, items: [], waiting: 0, unread: 0, lines: [], unavailable: [], at: null, notice: null }
  let view: DayView | null = null
  if (Array.isArray(day?.app?.classes)) view = appView(day.app)
  else if (Array.isArray(day?.lines)) view = { ...empty, lines: day.lines.map(l => clean(l, 500)).filter(l => l !== '') }
  else if (Array.isArray(day?.rows)) {
    view = {
      ...empty,
      unavailable: Array.isArray(day.unavailable) ? day.unavailable.map(u => clean(u)) : [],
      items: (day.rows as any[]).map(r => ({
        text: r.where === TRACKER ? unquoted(r.text) : clean(r.text),
        label: clean(r.where),
        gloss: null,
        named: [],
        session: null,
        url: webHref(r.url),
        at: typeof r.at === 'number' ? r.at : null,
        note: null,
        asked: null,
        since: null,
        minutes: null,
      })),
    }
  }
  return view === null ? { ...board, dayError: clean(day?.error) || 'no answer' } : { ...board, day: view, dayError: null }
}

const STATUS_TITLE = 'STATUS'
const STATUS_COLORS: StatusColor[] = ['error', 'warning', 'success', 'suggestion', 'dim']

function statusItem(value: unknown): StatusItem[] {
  const { text, color } = (typeof value === 'string' ? { text: value } : (value ?? {})) as { text?: unknown; color?: unknown }
  const said = clean(text)
  return said === '' ? [] : [{ text: said, color: STATUS_COLORS.includes(color as StatusColor) ? (color as StatusColor) : null }]
}

/** What a status_command printed, or why there is nothing to show of it. A row with no item is left out. */
export function applyStatus(board: Board, answer: unknown): Board {
  const given = answer as { error?: unknown; title?: unknown; at?: unknown; rows?: unknown } | null
  if (given?.error || !Array.isArray(given?.rows)) {
    const error = clean(given?.error) || 'status_command printed no rows'
    return { ...board, status: { title: board.status?.title ?? STATUS_TITLE, at: null, rows: [], error } }
  }
  const rows = (given.rows as any[]).flatMap(row => {
    const items = Array.isArray(row?.items) ? (row.items as unknown[]).flatMap(statusItem) : []
    return items.length > 0 ? [{ label: clean(row.label), items }] : []
  })
  const at = typeof given.at === 'string' ? Date.parse(given.at) : NaN
  return { ...board, status: { title: clean(given.title) || STATUS_TITLE, at: Number.isNaN(at) ? null : at, rows, error: null } }
}

export function applyRows(board: Board, rows: unknown, now: number): { board: Board; text: string } | { error: string } {
  if (!Array.isArray(rows) || rows.length === 0) return { error: 'rows must be a non-empty array' }
  let out = board
  for (const [i, row] of rows.entries()) {
    const { session, group, line, missing } = (row ?? {}) as Record<string, unknown>
    if (typeof session !== 'string' || session.trim() === '') return { error: `rows[${i}].session must be a non-empty string` }
    if (group !== null && !LINE_GROUPS.includes(group as LineGroup)) {
      return { error: `rows[${i}].group must be one of ${LINE_GROUPS.join(', ')} or null` }
    }
    if (line !== undefined && typeof line !== 'string') return { error: `rows[${i}].line must be a string` }
    if (missing !== undefined && typeof missing !== 'string') return { error: `rows[${i}].missing must be a string` }
    const name = session.trim()
    const { [name]: old, ...lines } = out.lines
    const isUnopened = old?.openedAt === null || Object.values(out.held).some(h => h.name === name && h.openedAt === null)
    const next: Line = { group: group as LineGroup, text: clean(line), ...(clean(missing) !== '' ? { missing: clean(missing) } : {}), at: now, ...(isUnopened ? { openedAt: null } : {}) }
    out = { ...out, lines: group === null ? lines : { ...lines, [name]: next } }
    if (group !== 'NEEDS_YOU') out = { ...out, stopped: out.stopped.filter(s => s.name !== name) }
    out = settle(out, name, group === 'NEEDS_YOU' ? ['maybe'] : ['maybe', 'question', 'note', 'block'], now)
  }
  const listed = new Set(board.sessions.map(s => s.name))
  const missing = rows.map((r: any) => r.session.trim()).filter(n => !listed.has(n))
  const note = missing.length > 0 ? ` Not listed: ${missing.join(', ')}` : ''
  return { board: out, text: `Set ${rows.length} rows.${note}` }
}

export type Ask = { id: string; name: string; question: number; dialog: number; where: 'window' | 'none' | 'parked' }

type Group = 'needs' | 'blocked' | 'working' | 'waiting' | 'parked' | 'idle'
type Counted = Exclude<Group, 'needs' | 'blocked'>

const LINE_TO: Record<LineGroup, 'needs' | Counted> = {
  NEEDS_YOU: 'needs', WORKING: 'working', WAITING_ON_OTHERS: 'waiting', IDLE: 'idle', PARKED: 'parked',
}

export type Kind = 'decision' | 'page' | 'change' | 'note' | 'app' | 'blocked' | 'closed' | 'result'

/** What waits on one session, or one thing of the day. `session` is the window a press shows, `url` the page a link opens. */
export type Entry = {
  title: string
  kind: Kind
  at: number | null
  badge: string | null
  parts: { label: string | null; text: string }[]
  note: string | null
  since: string | null
  minutes: number | null
  session: string | null
  url: string | null
  isParked: boolean
}

export type Section = { kind: Kind; title: string; gloss: string | null; entries: Entry[] }

const TITLES: [Kind, string][] = [['decision', 'Your decision'], ['page', 'Page to read'], ['change', 'Pull request'], ['note', 'Note']]

/** How one session goes, when nothing of it waits on the owner: the last thing said of it, and when; what is still missing. */
export type Progress = {
  name: string; at: number | null; text: string; missing: string | null
  isDone: boolean
  /** Of one that is done: why it stays, or null when nothing known keeps it. */
  open: string | null
  isParked: boolean
}

export type Going = 'working' | 'waiting' | 'finished' | 'idle' | 'parked'

export type View = {
  notices: string[]
  /** The heading over all of `sections`, or null with nothing in them. */
  now: string | null
  /** What waits on the owner, by section; `entries` are the same, in one list. */
  sections: Section[]
  entries: Entry[]
  blocked: Entry[]
  closed: Entry[]
  /** What parked sessions wrote when nobody was there. It waits for a look, not for an answer: out of the count. */
  results: Entry[]
  lines: string[]
  counts: Record<Counted, number>
  going: { group: Going; rows: Progress[] }[]
  detached: string[]
  empty: string | null
  groups: Record<string, Group>
}

/** One thing known of a session, before the things of one session are made one row. */
type Fact = { name: string; id: string; kind: Kind; at: number | null; text: string; movedAt?: number; isBeside?: boolean; label?: string; badge?: string }

const minutes = (ms: number) => Math.floor(ms / 60_000)
const oldestFirst = (a: Entry, b: Entry) => (a.at ?? Infinity) - (b.at ?? Infinity)
const isParked = (s: Listed) => s.status === 'parked' || s.status === 'waking'

/** The group of a session that has no item drawn. */
function groupOf(s: Listed, line: Line | undefined): Counted {
  const lined = line === undefined ? 'needs' : LINE_TO[line.group]
  // A park is newer than what was said to be going on.
  const isOver = isParked(s) && line !== undefined && lined === 'working' && (s.updatedAt ?? 0) > line.at
  if (lined !== 'needs' && !isOver) return lined
  if (s.status === 'busy') return 'working'
  if (isParked(s)) return 'parked'
  return s.report?.event === 'POSTED' ? 'waiting' : 'idle'
}

const GOING: Going[] = ['working', 'waiting', 'finished', 'idle', 'parked']
const SAME_TURN_MS = 10 * 60_000

/** DONE was its last report, and neither the owner nor the coordinator said anything else of it after. */
function isFinished(s: Listed, line: Line | undefined): boolean {
  const done = s.report?.event === 'DONE' ? s.report.at : null
  if (done === null || s.status === 'busy' || (s.ownerAt ?? -1) > done) return false
  return line === undefined || line.at <= done || line.group === 'IDLE' || (line.group === 'PARKED' && isParked(s))
}

const plain = (text: unknown) => said(typeof text === 'string' ? text.slice(0, 1000).replace(/(?<![\w/])\*\*(\S(?:.*?\S)??)\*\*(?![\w/])/g, '$1').replace(/`([^`]+)`/g, '$1') : text)

/** The newest of what the coordinator wrote, its last report and its last words. Words of the turn of one of the first two add nothing. */
function progressOf(s: Listed, line: Line | undefined, isFresh: boolean, isNamed: boolean): Progress {
  // A report later than the line may be of what was missing.
  const current = line !== undefined && line.at >= (s.report?.at ?? 0) ? line : undefined
  const known = current !== undefined && current.text !== '' ? { at: current.at, text: current.text }
    : s.report?.at != null && s.report.body !== '' ? { at: s.report.at, text: plain(s.report.body) } : null
  const spokeAfter = (at: number) => Boolean(s.text) && (s.textAt ?? 0) > at + SAME_TURN_MS
  const last = (known === null || spokeAfter(known.at)) && s.text ? { at: s.textAt ?? null, text: plain(s.text) } : known
  const waits = (s.waitsOn ?? []).filter(w => w !== 'a message').map(w => said(w)).join(', ')
  // What was missing may have come since: with the park, or with what it said later.
  const isOld = current !== undefined && (isParked(s) ? (s.updatedAt ?? 0) > current.at : spokeAfter(current.at))
  const missing = (isOld ? undefined : current?.missing) ?? (isParked(s) && waits !== '' ? clean(waits) : null)
  const isDone = isFinished(s, line)
  const reasons = [
    s.status === 'shell' ? 'a command of it still runs' : null,
    // The coordinator saw what it said before that line.
    spokeAfter(s.report?.at ?? 0) && (s.textAt ?? 0) > (current?.at ?? 0) ? 'it went on after its DONE' : null,
    isNamed ? 'the day list names it' : null,
    s.status === 'waking' ? 'it is waking up' : null,
    isFresh ? null : 'the session list is old',
    missing,
  ].filter(r => r !== null)
  return {
    name: s.name, at: last?.at ?? null, text: last?.text ?? 'Nothing said yet', isParked: isParked(s), isDone,
    missing: isDone && !isParked(s) ? null : missing, open: isDone && reasons.length > 0 ? reasons.join('; ') : null,
  }
}

/** What is known of a session that is left out is kept, for it may come back to another terminal, but not drawn. */
function withoutLeftOut(board: Board): Board {
  return withoutNames(board, new Set(board.leftOut.filter(name => !board.sessions.some(s => s.name === name))))
}

function withoutNames(board: Board, out: Set<string>): Board {
  if (out.size === 0) return board
  const without = <T,>(of: Record<string, T>, nameOf: (key: string, value: T) => string) =>
    Object.fromEntries(Object.entries(of).filter(([key, value]) => !out.has(nameOf(key, value))))
  return {
    ...board, held: without(board.held, (_, h) => h.name), lines: without(board.lines, name => name), marks: without(board.marks, name => name),
    known: board.known.filter(name => !out.has(name)),
  }
}

export function view(whole: Board, now: number): View {
  const board = withoutLeftOut(whole)
  const byName = new Map<string, Listed[]>()
  for (const s of board.sessions) byName.set(s.name, [...(byName.get(s.name) ?? []), s])
  const day = board.day
  const listAt = day?.isApp && board.dayError === null ? day.at : null
  const named = new Set(day?.isApp ? day.items.flatMap(i => i.named) : [])

  // What was asked shortly before the list may be of a session that opened while it was read; then all that is open of it counts.
  const isFresh = board.sweptAt !== null && now - board.sweptAt <= SWEEP_STALE_MS
  const newest = (name: string) =>
    Math.max(board.lines[name]?.group === 'NEEDS_YOU' ? board.lines[name]!.at : 0, ...Object.values(board.held).filter(h => h.name === name).map(h => h.at))
  const isClosed = (name: string, at: number) => isFresh && isGone(board, name) && Math.max(at, newest(name)) <= board.sweptAt! - SWEEP_STALE_MS
  /** An id tells two live sessions of one name apart. What was heard by the name alone is of neither, and is a row of its own. */
  const idOf = (name: string, id: string) => ((byName.get(name) ?? []).length > 1 ? id : '')

  // The items of an app keep their place and their words; a line of the tracker that names a session is of that session.
  const heard = [...Object.values(board.held).map(h => h.name), ...Object.keys(board.lines), ...Object.keys(board.marks)]
  const names = [...new Set([...byName.keys(), ...board.known, ...heard])].sort((a, b) => b.length - a.length)
  const items: Entry[] = []
  const needs: Fact[] = []
  const blocked: Fact[] = []
  const closed: Fact[] = []
  for (const i of day?.items ?? []) {
    const isNote = !day!.isApp && i.label === TRACKER
    const name = isNote ? names.find(n => i.text.startsWith(`${n}: `)) : undefined
    if (name !== undefined) {
      if (i.at !== null && i.at <= (board.marks[name]?.note ?? -1)) continue
      ;(isClosed(name, i.at ?? 0) ? closed : needs).push({ name, id: '', kind: 'decision', at: i.at, text: i.text.slice(name.length + 2) })
      continue
    }
    const sessions = i.session === null ? [] : (byName.get(i.session) ?? [])
    const isChange = !day!.isApp && !isNote
    items.push({
      title: isChange ? (i.label ?? '') : i.text, kind: day!.isApp ? 'app' : isNote ? 'note' : 'change', at: i.at, badge: null,
      parts: isChange ? [{ label: null, text: i.text }] : [], note: i.note, since: i.since, minutes: i.minutes, session: i.session, url: i.url,
      isParked: sessions.length > 0 && sessions.every(isParked),
    })
  }

  // What the sweep alone knows: it is drawn for as long as the sweep shows it.
  const seen = new Map<Listed, Group>()
  for (const s of board.sessions) {
    const before = needs.length
    const of = { name: s.name, id: idOf(s.name, s.id ?? ''), kind: 'decision' as const }
    if (s.status === 'waiting') needs.push({ ...of, at: s.updatedAt, text: '', badge: clean(s.waitingFor) || 'waiting' })
    const stop = board.stopped.find(stop => stop.isSeen && stop.id === s.id)
    if (stop !== undefined) needs.push({ ...of, at: stop.at, text: `Waits for an order. You said No to: ${stop.what}`, badge: 'stopped by your No' })
    if (isParked(s) && s.error) needs.push({ ...of, at: s.updatedAt, label: 'Park error', text: clean(s.error) })
    for (const a of s.asks.filter(a => a.group === 'maybe')) {
      const at = a.at ?? 0
      const isAnswered = at <= (board.marks[s.name]?.maybe ?? -1) || (s.ownerAt ?? -1) > at
      const isListed = named.has(s.name) && listAt !== null && at < listAt
      if (!isAnswered && !isListed) needs.push({ ...of, at: a.at, label: 'Maybe', text: said(a.text) })
    }
    if (needs.length > before) seen.set(s, 'needs')
  }

  // What is kept here, of a session listed or not.
  const mark = (name: string, id: string, group: Group) => {
    for (const s of byName.get(name) ?? []) {
      if (id !== '' && id !== s.id) continue
      if (seen.get(s) !== 'needs') seen.set(s, group)
    }
  }
  for (const f of needs) mark(f.name, f.id, 'needs')
  const held = Object.values(board.held)
  for (const h of held) {
    // Heard by its name and read in one of two sessions with that name: it is one. With one session left, the newer of the two is.
    const isPair = (byName.get(h.name) ?? []).length > 1
    if (held.some(o => (o.id === '') !== (h.id === '') && o.name === h.name && o.kind === h.kind && o.text === h.text &&
      (isPair || o.at === h.at ? h.id === '' : o.at > h.at))) continue
    const isBlock = h.kind === 'block'
    const fact: Fact = { name: h.name, id: idOf(h.name, h.id), movedAt: h.movedAt, isBeside: h.isBeside, kind: isBlock ? 'blocked' : h.kind === 'PAGE-READY' ? 'page' : 'decision', at: h.at, text: h.text }
    if (isClosed(h.name, h.at)) closed.push(fact)
    else {
      ;(isBlock ? blocked : needs).push(fact)
      mark(h.name, fact.id, isBlock ? 'blocked' : 'needs')
    }
  }

  /** Whether the day list draws all that this session asks: each question by a row of its own that says when it was `asked`. A row that only
   *  names the session may be of anything, so without that time both are drawn: a double is better than a lost question. */
  const isInList = (name: string, facts: Fact[], line: Line | undefined): boolean => {
    if (listAt === null || facts.length === 0 || (byName.get(name)?.length ?? 0) > 1) return false
    // A block, a dialog, a park error or a maybe is no question that the list could name.
    if (facts.some(f => f.kind === 'blocked' || f.badge !== undefined || f.label !== undefined)) return false
    // The coordinator's words stand for the question under them, unless they came after the list.
    if (line !== undefined && line.text !== '' && (line.at > listAt || !facts.some(f => covers(line, f)))) return false
    const times = day!.items.flatMap(i => (i.asked !== null && i.named.includes(name) ? [i.asked] : []))
    return facts.every(f => {
      // The sweep keeps a time it could not tell as 0. One asked after the list is another question, however close.
      const n = times.findIndex(asked => f.at !== null && f.at > 0 && f.at <= listAt && Math.abs(f.at - asked) < HEARD_LATE_MS)
      return n >= 0 && times.splice(n, 1).length > 0
    })
  }

  /** One row for each session: under a line of the coordinator, only what came after it is drawn, and what is no question of the session's. */
  const rowsOf = (facts: Fact[], isGoneNow: boolean): Entry[] => {
    const lines = Object.entries(board.lines).filter(([name, l]) => l.group === 'NEEDS_YOU' && isClosed(name, l.at) === isGoneNow)
    const keys = new Map<string, Fact[]>()
    for (const f of facts) keys.set(JSON.stringify([f.name, f.id]), [...(keys.get(JSON.stringify([f.name, f.id])) ?? []), f])
    for (const [name] of lines) if (!keys.has(JSON.stringify([name, '']))) keys.set(JSON.stringify([name, '']), [])
    return [...keys].flatMap(([key, own]) => {
      const [name, id] = JSON.parse(key) as [string, string]
      const line = id === '' ? lines.find(([n]) => n === name)?.[1] : undefined
      if (!isGoneNow && isInList(name, own, line)) return []
      const isCovered = (f: Fact) => line !== undefined && f.label === undefined && f.kind !== 'blocked' && covers(line, f)
      const drawn = own.filter(f => f.text !== '' && !isCovered(f)).sort((a, b) => Number(a.kind === 'blocked') - Number(b.kind === 'blocked') || (a.at ?? 0) - (b.at ?? 0))
      const asked = own.filter(f => f.kind !== 'blocked')
      const times = (asked.length > 0 ? asked : own).flatMap(f => (f.at === null ? [] : [f.at]))
      const sessions = byName.get(name) ?? []
      const isAlone = asked.length === 0 && line === undefined
      return {
        title: clean(name),
        kind: isGoneNow ? 'closed' : isAlone ? 'blocked' : asked.length > 0 && asked.every(f => f.kind === 'page') ? 'page' : 'decision',
        at: times.length > 0 && (asked.length > 0 || line === undefined) ? Math.min(...times) : (line?.at ?? null),
        badge: own.find(f => f.badge !== undefined)?.badge ?? (!isGoneNow && board.sweptAt !== null && !byName.has(name) ? 'not listed' : null),
        parts: [
          ...(line !== undefined && line.text !== '' ? [{ label: null, text: line.text }] : []),
          ...drawn.map(f => ({ label: f.label ?? (f.kind === 'blocked' && !isAlone ? 'Blocked' : null), text: f.text })),
        ],
        note: null, since: null, minutes: null, session: isGoneNow ? null : name, url: null,
        isParked: sessions.length > 0 && sessions.every(isParked),
      }
    })
  }
  for (const [name, line] of Object.entries(board.lines)) if (line.group === 'NEEDS_YOU' && !isClosed(name, line.at)) mark(name, '', 'needs')
  const rows = rowsOf([...needs, ...blocked], false).sort(oldestFirst)
  const gone = rowsOf(closed, true).sort(oldestFirst)

  const results = board.sessions.flatMap((s): Entry[] => {
    const first = (s.lastText ?? '').split('\n').map(l => clean(l)).find(l => l !== '')
    if (!isParked(s) || first === undefined || s.lastTextAt == null || now - s.lastTextAt > RESULT_MS) return []
    return [{
      title: clean(s.name), kind: 'result', at: s.lastTextAt, badge: null, parts: [{ label: null, text: said(first.replace(/^#+ /, '')) }],
      note: null, since: null, minutes: null, session: s.name, url: null, isParked: true,
    }]
  }).sort(oldestFirst)

  const counts = { working: 0, waiting: day?.waiting ?? 0, parked: 0, idle: 0 }
  const going: Record<Going, Progress[]> = { working: [], waiting: [], finished: [], idle: [], parked: [] }
  const groups: Record<string, Group> = {}
  for (const [name, line] of Object.entries(board.lines)) {
    if (!byName.has(name) && line.group === 'NEEDS_YOU' && !isClosed(name, line.at)) groups[name] = 'needs'
  }
  for (const f of [...blocked, ...needs]) if (!byName.has(f.name) && groups[f.name] !== 'needs') groups[f.name] = f.kind === 'blocked' ? 'blocked' : 'needs'
  for (const s of board.sessions) {
    let group = seen.get(s)
    if (group === undefined) {
      const line = board.lines[s.name]
      const counted = groupOf(s, line)
      counts[counted]++
      group = counted
      const row = progressOf(s, line, isFresh && board.sweepError === null, named.has(s.name))
      going[row.isDone && !row.isParked ? 'finished' : counted].push(row)
    }
    if (groups[s.name] !== 'needs') groups[s.name] = group
  }

  // The classes of a day command come first, in its order.
  const sections: Section[] = []
  for (const [n, i] of (day?.items ?? []).entries()) {
    if (!day!.isApp) break
    const title = i.label ?? ''
    const last = sections.at(-1)
    if (last?.title === title && last.gloss === i.gloss) last.entries.push(items[n]!)
    else sections.push({ kind: 'app', title, gloss: i.gloss, entries: [items[n]!] })
  }
  const listed = [...rows, ...items.filter(i => i.kind !== 'app').sort(oldestFirst)]
  for (const [kind, title] of TITLES) {
    const own = listed.filter(e => e.kind === kind)
    if (own.length > 0) sections.push({ kind, title, gloss: null, entries: own })
  }
  const entries = sections.flatMap(s => s.entries)
  const newestFirst = (a: Progress, b: Progress) => (b.at ?? 0) - (a.at ?? 0)
  const goes = GOING.map(group => ({ group, rows: going[group].sort(newestFirst) })).filter(g => g.rows.length > 0)
  const stuck = rows.filter(e => e.kind === 'blocked')
  const timed = entries.flatMap(e => (e.minutes === null ? [] : [e.minutes]))
  const total = timed.length > 0 ? ` · about ${Math.round(timed.reduce((sum, m) => sum + m, 0))} min` : ''
  const waits = entries.length === 1 ? '1 thing waits' : `${entries.length} things wait`
  const heading = entries.length > 0 ? `NOW · ${waits} on you${total}` : null

  const notices: string[] = []
  if (board.sweepError !== null) notices.push(`Sessions could not be read: ${board.sweepError}`)
  const sweptAgo = board.sweptAt === null ? 0 : now - board.sweptAt
  if (sweptAgo > SWEEP_STALE_MS) notices.push(`The session list is ${minutes(sweptAgo)} min old`)
  if (board.missed.length > 0) notices.push(`Not read: the live session with pid ${board.missed.join(', ')}`)
  const unread = board.sessions.filter(s => s.partial || (!s.text && !s.report))
  if (unread.length > 0) notices.push(`Not read, or nothing said yet: ${unread.map(s => clean(s.name)).join(', ')}`)
  if (board.dayError !== null) notices.push(`The day could not be read: ${board.dayError}`)
  if (day?.at != null && now - day.at > DAY_STALE_MS) notices.push(`The day list is ${minutes(now - day.at)} min old`)
  if (day?.notice != null) notices.push(day.notice)
  if (day !== null && day.unread > 0) notices.push(`Rows of the day list that could not be read: ${day.unread}`)
  for (const u of day?.unavailable ?? []) notices.push(`not looked at: ${u}`)

  const lines = day?.lines ?? []
  const hasRead = (board.sweptAt !== null || board.sweepError !== null) && (day !== null || board.dayError !== null)
  const empty = entries.length + lines.length + stuck.length + gone.length + results.length > 0 ? null
    : !hasRead ? 'Reading...'
    : notices.length > 0 ? 'Nothing listed, but not everything could be read'
    : 'Nothing waits on you'
  const detached = board.detached.filter(n => groups[n] !== 'waiting' && groups[n] !== 'parked')

  return { notices, now: heading, sections, entries, blocked: stuck, closed: gone, results, lines, counts, going: goes, detached, empty, groups }
}

const TAGS: Record<Group, string> = { needs: 'YOU', blocked: 'WAIT', working: 'WORK', waiting: 'WAIT', parked: '', idle: '' }

export function tags(board: Board, now: number): Record<string, string> {
  return Object.fromEntries(Object.entries(view(board, now).groups).map(([name, group]) => [name, TAGS[group]]))
}

const FREE_MS = 10 * 60_000
const REPORTED = ['POSTED', 'DONE', 'UPDATE']

/** The sessions that reported after the owner's last word there, hold nothing of the owner's and have been quiet for a while. */
export function freeOf(board: Board, now: number): { id: string; name: string; at: number }[] {
  const { groups } = view(board, now)
  const inDay = new Set((board.day?.items ?? []).flatMap(i => [...i.named, ...(i.session === null ? [] : [i.session])]))
  return board.sessions.flatMap(s => {
    const isFree = s.id !== null && s.status === 'idle' && !board.leftOut.includes(s.name) && !board.detached.includes(s.name) && board.sessions.filter(o => o.name === s.name).length === 1
      && groups[s.name] !== 'needs' && !inDay.has(s.name) && !s.asks.some(a => a.group === 'owner' || a.group === 'maybe')
      && s.report?.at != null && REPORTED.includes(s.report.event) && s.report.at > (s.ownerAt ?? 0)
      && s.updatedAt !== null && now - s.updatedAt > FREE_MS
    return isFree ? [{ id: s.id!, name: s.name, at: s.updatedAt! }] : []
  })
}

export function age(at: number | null, now: number): string {
  if (at === null) return ''
  const min = Math.max(0, minutes(now - at))
  return min < 60 ? `${min} min ago` : min < 48 * 60 ? `${Math.floor(min / 60)} h ago` : `${Math.floor(min / 1440)} d ago`
}

/** What each session itself asks of the owner, for scripts/attend.py. A last text that ends in a question, with no report, asks
 *  too. A report that the owner may have answered and a line of the coordinator open no window, and a name that two sessions have says no one window. A parked one is told too: its window went with the park, not by the owner. */
export function asksOf(board: Board): Ask[] {
  return board.sessions.flatMap(s => {
    if (s.id === null || board.leftOut.includes(s.name) || board.sessions.filter(o => o.name === s.name).length > 1) return []
    const times = Object.values(board.held).filter(h => h.name === s.name && classOf(h.kind) === 'question').map(h => h.at)
    const last = s.asks.find(a => a.group === 'maybe' && a.at !== null && a.at === s.textAt)?.at ?? 0
    const isReported = s.report?.at != null && last - s.report.at < FREE_MS // the same turn, as far as anybody can tell
    if (last > 0 && !isReported && last > (board.marks[s.name]?.maybe ?? -1) && last > (s.ownerAt ?? -1) && !isParked(s)) times.push(last)
    const dialog = s.status === 'waiting' ? (s.updatedAt ?? 0) : 0
    if (times.length === 0 && dialog === 0) return []
    const where = isParked(s) ? 'parked' : board.detached.includes(s.name) ? 'none' : 'window'
    return [{ id: s.id, name: s.name, question: Math.max(0, ...times), dialog, where }]
  })
}
