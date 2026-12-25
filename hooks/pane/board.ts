// What the pane holds and what it shows of it. No call on `$` here.
import type { Board, DayView, Held, Item, Line, LineGroup, Listed, Marks } from '../../types'
import { clean, webHref } from './text'

export const EMPTY: Board = {
  held: {}, marks: {}, lines: {}, sessions: [], known: [], detached: [], missed: [], sweptAt: null, sweepError: null, day: null, dayError: null,
}
export const LINE_GROUPS: LineGroup[] = ['NEEDS_YOU', 'WORKING', 'WAITING_ON_OTHERS', 'IDLE', 'PARKED']

const DAY_STALE_MS = 10 * 60_000
const SWEEP_STALE_MS = 2 * 60_000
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
      return [{ name: (from || m[1]!).trim(), written, event: events[written]!, body: m[3]! }]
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
//   line of NEEDS_YOU    a later set_rows for that session
//   question, per kind   POSTED, DONE, the owner writing there, a later set_rows other than NEEDS_YOU
//   block                UPDATE, POSTED, DONE, a later set_rows other than NEEDS_YOU
//   maybe                any later set_rows, the owner writing there, a newer list of the day app that names the session
//   dialog, park error   the sweep no longer shows them
// What a closed session left open is still shown, apart and out of the count.

const classOf = (kind: Held['kind']) => (kind === 'block' ? 'block' : 'question')
const isOpening = (h: Held, at: number) => h.openedAt !== undefined && at <= (h.openedAt ?? at)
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

/** What is open of a session goes to its successor, unless that one holds something of its kind: then it stays, and none is lost.
 *  The old name's transcript still has what went, so it is settled there. */
function move(board: Board, from: string, to: string, now: number): Board {
  let out = board
  for (const h of Object.values(board.held).filter(h => h.name === from)) {
    if (Object.values(out.held).some(o => o.name === to && o.kind === h.kind)) continue
    out = settle(out, from, [classOf(h.kind)], now)
    out = keep(out, { ...h, name: to, id: '', openedAt: null })
  }
  if (out.lines[from] === undefined) return out
  const { [from]: line, ...lines } = out.lines
  const own = lines[to]
  return { ...out, lines: own !== undefined && own.at >= line!.at ? lines : { ...lines, [to]: line! } }
}

export function applyReport(board: Board, text: string, events: Record<string, string>, now: number): Board {
  let out = board
  for (const { name, written, event, body } of reportsIn(text, events)) {
    const asked = (kind: Held['kind']) => keep(out, { name, kind, id: '', label: written, text: clean(body), at: now })
    if (QUESTIONS.includes(event)) out = asked(event as Held['kind'])
    else if (BLOCKS.includes(event)) out = asked('block')
    else if (event === 'POSTED' || event === 'DONE') out = settle(out, name, ['question', 'block'], now)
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

export function applySweep(board: Board, answer: unknown, now: number): Board {
  const sweep = answer as { error?: unknown; sessions?: unknown; detached?: unknown; unreadable?: unknown } | null
  if (!Array.isArray(sweep?.sessions)) return { ...board, sweepError: clean(sweep?.error) || 'no answer' }
  const sessions = sweep.sessions as Listed[]
  let out: Board = {
    ...board,
    sessions,
    known: [...new Set([...board.known, ...sessions.map(s => s.name)])],
    detached: Array.isArray(sweep.detached) ? (sweep.detached as string[]) : [],
    missed: Array.isArray(sweep.unreadable) ? (sweep.unreadable as number[]) : [],
    sweptAt: now,
    sweepError: null,
  }
  for (const s of sessions) {
    const only = sessions.filter(other => other.name === s.name).length > 1 ? (s.id ?? '') : undefined
    const id = only ?? ''
    if (s.ownerAt != null) {
      out = settle(out, s.name, ['question'], s.ownerAt, only, true)
      const opened = Object.entries(out.held).map(([k, h]) => [k, h.name === s.name && h.openedAt === null ? { ...h, openedAt: s.ownerAt } : h])
      out = { ...out, held: Object.fromEntries(opened) }
    }
    const last = s.report
    const isClosing = last?.event === 'POSTED' || last?.event === 'DONE'
    if (last?.at != null && isClosing) out = settle(out, s.name, ['question', 'block'], last.at, only)
    if (last?.at != null && last.event === 'UPDATE') out = settle(out, s.name, ['block'], last.at, only)
    for (const q of s.questions) {
      out = fromSweep(out, { name: s.name, kind: q.event as Held['kind'], id, label: q.label, text: clean(q.body), at: q.at ?? 0 })
    }
    for (const a of s.asks.filter(a => a.group === 'blocked')) {
      out = fromSweep(out, { name: s.name, kind: 'block', id, label: null, text: clean(a.text), at: a.at ?? 0 })
    }
  }
  return out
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
      const minutes = typeof r.minutes === 'number' ? `about ${r.minutes} min` : null
      items.push({
        text: clean(r.text),
        label: str(c.label) ?? str(c.id),
        named: [r.session, r.where].filter((n): n is string => typeof n === 'string'),
        session,
        url: webHref(r.url),
        at: null,
        meta: [str(r.since), minutes, str(r.note)].filter(p => p !== null).join(' · '),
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
        text: clean(r.text),
        label: clean(r.where),
        named: [],
        session: null,
        url: webHref(r.url),
        at: typeof r.at === 'number' ? r.at : null,
        meta: '',
      })),
    }
  }
  return view === null ? { ...board, dayError: clean(day?.error) || 'no answer' } : { ...board, day: view, dayError: null }
}

export function applyRows(board: Board, rows: unknown, now: number): { board: Board; text: string } | { error: string } {
  if (!Array.isArray(rows) || rows.length === 0) return { error: 'rows must be a non-empty array' }
  let out = board
  for (const [i, row] of rows.entries()) {
    const { session, group, line } = (row ?? {}) as Record<string, unknown>
    if (typeof session !== 'string' || session.trim() === '') return { error: `rows[${i}].session must be a non-empty string` }
    if (group !== null && !LINE_GROUPS.includes(group as LineGroup)) {
      return { error: `rows[${i}].group must be one of ${LINE_GROUPS.join(', ')} or null` }
    }
    if (line !== undefined && typeof line !== 'string') return { error: `rows[${i}].line must be a string` }
    const name = session.trim()
    const { [name]: _old, ...lines } = out.lines
    out = { ...out, lines: group === null ? lines : { ...lines, [name]: { group: group as LineGroup, text: clean(line), at: now } } }
    out = settle(out, name, group === 'NEEDS_YOU' ? ['maybe'] : ['maybe', 'question', 'block'], now)
  }
  const listed = new Set(board.sessions.map(s => s.name))
  const missing = rows.map((r: any) => r.session.trim()).filter(n => !listed.has(n))
  const note = missing.length > 0 ? ` Not listed: ${missing.join(', ')}` : ''
  return { board: out, text: `Set ${rows.length} rows.${note}` }
}

type Group = 'needs' | 'blocked' | 'working' | 'waiting' | 'parked' | 'idle'
type Counted = Exclude<Group, 'needs' | 'blocked'>

const LINE_TO: Record<LineGroup, 'needs' | Counted> = {
  NEEDS_YOU: 'needs', WORKING: 'working', WAITING_ON_OTHERS: 'waiting', IDLE: 'idle', PARKED: 'parked',
}

/** One thing that waits. `session` is the window a press shows, `url` the page a link opens. */
export type Entry = {
  title: string
  at: number | null
  badge: string | null
  label: string | null
  text: string
  meta: string
  session: string | null
  url: string | null
  stale: boolean
  isParked: boolean
}

export type View = {
  notices: string[]
  entries: Entry[]
  blocked: Entry[]
  closed: Entry[]
  lines: string[]
  counts: Record<Counted, number>
  detached: string[]
  empty: string | null
  groups: Record<string, Group>
}

const minutes = (ms: number) => Math.floor(ms / 60_000)
const oldestFirst = (a: Entry, b: Entry) => (a.at ?? Infinity) - (b.at ?? Infinity)
const isParked = (s: Listed) => s.status === 'parked' || s.status === 'waking'

/** The group of a session that has no item drawn. */
function groupOf(s: Listed, line: Line | undefined): Counted {
  const lined = line === undefined ? 'needs' : LINE_TO[line.group]
  if (lined !== 'needs') return lined
  if (s.status === 'busy') return 'working'
  if (isParked(s)) return 'parked'
  return s.report?.event === 'POSTED' ? 'waiting' : 'idle'
}

export function view(board: Board, now: number): View {
  const byName = new Map<string, Listed[]>()
  for (const s of board.sessions) byName.set(s.name, [...(byName.get(s.name) ?? []), s])
  const day = board.day
  const listAt = day?.isApp && board.dayError === null ? day.at : null
  const named = new Set(day?.isApp ? day.items.flatMap(i => i.named) : [])

  const entry = (name: string, more: Partial<Entry>): Entry => {
    const sessions = byName.get(name) ?? []
    return {
      title: clean(name), at: null, badge: null, label: null, text: '', meta: '', session: name, url: null, stale: false,
      isParked: sessions.length > 0 && sessions.every(isParked), ...more,
    }
  }
  const needs: Entry[] = []
  const blocked: Entry[] = []
  const closed: Entry[] = []

  // What the sweep alone knows: it is drawn for as long as the sweep shows it.
  const seen = new Map<Listed, Group>()
  for (const s of board.sessions) {
    const before = needs.length
    if (s.status === 'waiting') needs.push(entry(s.name, { at: s.updatedAt, badge: clean(s.waitingFor) || 'waiting' }))
    if (isParked(s) && s.error) needs.push(entry(s.name, { at: s.updatedAt, label: 'PARK ERROR', text: clean(s.error) }))
    for (const a of s.asks.filter(a => a.group === 'maybe')) {
      const at = a.at ?? 0
      const isAnswered = at <= (board.marks[s.name]?.maybe ?? -1) || (s.ownerAt ?? -1) > at
      const isListed = named.has(s.name) && listAt !== null && at < listAt
      if (!isAnswered && !isListed) needs.push(entry(s.name, { at: a.at, label: 'MAYBE', text: clean(a.text) }))
    }
    if (needs.length > before) seen.set(s, 'needs')
  }

  // What is kept here, of a session listed or not. What was asked shortly before the list may be of one that opened while it was read.
  const isFresh = board.sweptAt !== null && now - board.sweptAt <= SWEEP_STALE_MS
  const isClosed = (name: string, at: number) => isFresh && isGone(board, name) && at <= board.sweptAt! - SWEEP_STALE_MS
  const unlisted = (name: string) => (board.sweptAt !== null && !byName.has(name) ? { badge: 'not listed' } : {})
  const mark = (name: string, id: string, group: Group) => {
    for (const s of byName.get(name) ?? []) {
      if (id !== '' && id !== s.id) continue
      if (seen.get(s) !== 'needs') seen.set(s, group)
    }
  }
  for (const [name, line] of Object.entries(board.lines)) {
    if (line.group !== 'NEEDS_YOU') continue
    if (isClosed(name, line.at)) {
      closed.push(entry(name, { at: line.at, text: line.text, session: null }))
      continue
    }
    const stale = (byName.get(name) ?? []).some(s => (s.updatedAt ?? 0) > line.at)
    needs.push(entry(name, { at: line.at, text: line.text, stale, ...unlisted(name) }))
    mark(name, '', 'needs')
  }
  const held = Object.values(board.held)
  for (const h of held) {
    // Heard by its name and read in one of two sessions with that name: it is one.
    if (h.id === '' && held.some(o => o.id !== '' && o.name === h.name && o.kind === h.kind && o.text === h.text)) continue
    if (isClosed(h.name, h.at)) {
      closed.push(entry(h.name, { at: h.at, label: h.label, text: h.text, session: null }))
      continue
    }
    const row = entry(h.name, { at: h.at, label: h.label, text: h.text, ...unlisted(h.name) })
    if (h.kind === 'block') blocked.push(row)
    else needs.push(row)
    mark(h.name, h.id, h.kind === 'block' ? 'blocked' : 'needs')
  }

  const counts = { working: 0, waiting: day?.waiting ?? 0, parked: 0, idle: 0 }
  const groups: Record<string, Group> = {}
  for (const [name, line] of Object.entries(board.lines)) {
    if (!byName.has(name) && line.group === 'NEEDS_YOU' && !isClosed(name, line.at)) groups[name] = 'needs'
  }
  for (const h of held) if (!byName.has(h.name) && !isClosed(h.name, h.at) && groups[h.name] !== 'needs') groups[h.name] = h.kind === 'block' ? 'blocked' : 'needs'
  for (const s of board.sessions) {
    let group = seen.get(s)
    if (group === undefined) {
      const counted = groupOf(s, board.lines[s.name])
      counts[counted]++
      group = counted
    }
    if (groups[s.name] !== 'needs') groups[s.name] = group
  }

  const items = (day?.items ?? []).map(i => {
    const sessions = i.session === null ? [] : (byName.get(i.session) ?? [])
    return {
      title: i.text, at: i.at, badge: null, label: i.label, text: '', meta: i.meta, session: i.session, url: i.url, stale: false,
      isParked: sessions.length > 0 && sessions.every(isParked),
    }
  })
  // A day command's list comes first, in its order.
  const entries = day?.isApp ? [...items, ...needs.sort(oldestFirst)] : [...needs, ...items].sort(oldestFirst)
  blocked.sort(oldestFirst)
  closed.sort(oldestFirst)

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
  const empty = entries.length + lines.length + blocked.length + closed.length > 0 ? null
    : !hasRead ? 'Reading...'
    : notices.length > 0 ? 'Nothing listed, but not everything could be read'
    : 'Nothing waits on you'
  const detached = board.detached.filter(n => groups[n] !== 'waiting' && groups[n] !== 'parked')

  return { notices, entries, blocked, closed, lines, counts, detached, empty, groups }
}

const TAGS: Record<Group, string> = { needs: 'YOU', blocked: 'WAIT', working: 'WORK', waiting: 'WAIT', parked: '', idle: '' }

export function tags(board: Board, now: number): Record<string, string> {
  return Object.fromEntries(Object.entries(view(board, now).groups).map(([name, group]) => [name, TAGS[group]]))
}

export function age(at: number | null, now: number): string {
  if (at === null) return ''
  const min = Math.max(0, minutes(now - at))
  return min < 60 ? `${min} min ago` : `${Math.floor(min / 60)} h ago`
}
