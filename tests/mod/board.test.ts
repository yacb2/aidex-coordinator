// The pure rules of the pane: the pane is a union of items, and each item goes only by its own settling.
import { expect, test } from 'claude-code/testing'

import { EMPTY, age, applyDay, applyReport, applyRows, applySweep, view } from '../../hooks/pane/board'
import type { Board, Listed } from '../../types'
import { EVENTS, NOW } from './world'

const MIN = 60_000
const T = (min: number) => NOW + min * MIN
const listed = (name: string, more: Partial<Listed> = {}): Listed => ({
  id: name, name, status: 'idle', waitingFor: null, updatedAt: T(-1), ownerAt: null, report: null, asks: [], questions: [], text: 'Done.',
  error: null, partial: false, ...more,
})
const swept = (board: Board, sessions: Listed[], at = NOW, more = {}) =>
  applySweep(board, { sessions, detached: [], unreadable: [], ...more }, at)
const got = (board: Board, line: string, at = NOW) => applyReport(board, line, EVENTS, at)
const set = (board: Board, group: string | null, at = NOW, name = 'a', line = 'LINE') =>
  (applyRows(board, [{ session: name, group, line }], at) as { board: Board }).board
const ask = (group: string, text: string, min: number) => ({ group, text, at: T(min) })
const question = (event: string, body: string, min: number) => ({ event, label: event, body, at: T(min) })
const titles = (board: Board, at = NOW) => view(board, at).entries.map(e => e.title)
const blocked = (board: Board, at = NOW) => view(board, at).blocked.map(e => e.title)
const texts = (board: Board, at = NOW) => view(board, at).entries.map(e => e.text)
const closed = (board: Board, at = NOW) => view(board, at).closed.map(e => [e.title, e.text])
const rows = (board: Board, at = NOW) => [...view(board, at).entries, ...view(board, at).blocked, ...view(board, at).closed]

// ---- the table: every kind of item against every event ----

type World = { board: Board; session: Listed }
const world = (session: Listed, board: Board = EMPTY): World => ({ session, board: swept(board, [session], T(-9)) })

const ITEMS = {
  line: () => {
    const w = world(listed('a'))
    return { ...w, board: set(w.board, 'NEEDS_YOU', T(-10)) }
  },
  question: () => world(listed('a', { questions: [question('NEEDS-OWNER', 'Q', -10)] })),
  page: () => {
    const w = world(listed('a'))
    return { ...w, board: got(w.board, '[a] PAGE-READY: Q', T(-10)) }
  },
  dialog: () => world(listed('a', { status: 'waiting', waitingFor: 'permission' })),
  parkError: () => world(listed('a', { status: 'parked', error: 'boom' })),
  block: () => world(listed('a', { asks: [ask('blocked', 'BLOCK', -10)] })),
  maybe: () => world(listed('a', { asks: [ask('maybe', 'MAYBE?', -10)] })),
}
type Item = keyof typeof ITEMS

const IS: Record<Item, (e: ReturnType<typeof rows>[number]) => boolean> = {
  line: e => e.text === 'LINE',
  question: e => e.label === 'NEEDS-OWNER' && e.text === 'Q',
  page: e => e.label === 'PAGE-READY' && e.text === 'Q',
  dialog: e => e.badge === 'permission',
  parkError: e => e.label === 'PARK ERROR',
  block: e => e.text === 'BLOCK',
  maybe: e => e.label === 'MAYBE',
}

const report = (line: string) => (w: World) => ({ ...w, board: got(w.board, `[a] ${line}`) })
const rowsSet = (group: string | null) => (w: World) => ({ ...w, board: set(w.board, group, NOW, 'a', 'LINE') })
const seen = (w: World, more: Partial<Listed>) => {
  const session = { ...w.session, ...more }
  return { session, board: swept(w.board, [session]) }
}
const appList = (w: World) => ({
  ...w,
  board: applyDay(w.board, {
    app: { at: new Date(T(5)).toISOString(), classes: [{ id: 'q', rows: [{ text: 'app row', session: 'a' }] }] },
  }),
})

const EVENTS_OF_A_SESSION: Record<string, (w: World) => World> = {
  'nothing': w => w,
  'set_rows NEEDS_YOU': rowsSet('NEEDS_YOU'),
  'set_rows WORKING': rowsSet('WORKING'),
  'set_rows null': rowsSet(null),
  'POSTED': report('POSTED: up'),
  'DONE': report('DONE: merged'),
  'UPDATE': report('UPDATE: moved'),
  'OWNER-TURN': report('OWNER-TURN: looked'),
  'a newer question of another kind': w => report(`${w.session.questions.length > 0 ? 'PAGE-READY' : 'NEEDS-OWNER'}: another`)(w),
  'busy': w => seen(w, { status: 'busy', waitingFor: null, error: null }),
  'the owner wrote there': w => seen(w, { ownerAt: T(-1), questions: [] }),
  'a newer app list': appList,
}

// The events that take each item away; every other one leaves it.
const SETTLES: Record<Item, string[]> = {
  line: ['set_rows WORKING', 'set_rows null'],
  question: ['set_rows WORKING', 'set_rows null', 'POSTED', 'DONE', 'the owner wrote there'],
  // The newer question of the table is of the other kind, so the page stays.
  page: ['set_rows WORKING', 'set_rows null', 'POSTED', 'DONE', 'the owner wrote there'],
  dialog: ['busy'],
  parkError: ['busy'],
  block: ['set_rows WORKING', 'set_rows null', 'POSTED', 'DONE', 'UPDATE'],
  maybe: ['set_rows NEEDS_YOU', 'set_rows WORKING', 'set_rows null', 'the owner wrote there', 'a newer app list'],
}
// What only the sweep knows of goes with the session; the rest stays, out of the count.
const ONLY_SWEPT: Item[] = ['dialog', 'parkError', 'maybe']

for (const item of Object.keys(ITEMS) as Item[]) {
  test(`the rule for a ${item}`, () => {
    for (const [event, happen] of Object.entries(EVENTS_OF_A_SESSION)) {
      const before = ITEMS[item]()
      expect(rows(before.board).some(IS[item]), `${item} is there before ${event}`).toBe(true)
      const after = happen(before)
      const left = !SETTLES[item].includes(event)
      // The same sweep again, 6 minutes on: what was settled does not come back.
      const later = swept(after.board, [after.session], T(6))
      expect(rows(later, T(6)).some(IS[item]), `${item} after ${event}`).toBe(left)
      const gone = swept(after.board, [], T(6))
      const found = rows(gone, T(6)).filter(IS[item])
      expect(found.length > 0, `${item} after ${event}, unlisted`).toBe(left && !ONLY_SWEPT.includes(item))
      expect(view(gone, T(6)).closed.filter(IS[item]), `${item} after ${event}, closed`).toEqual(found)
    }
  })
}

// ---- beside the table ----

test('a question of the sweep newer than what settled the last one is shown', () => {
  const w = ITEMS.question()
  const done = got(w.board, '[a] DONE: x')
  const next = listed('a', { questions: [question('NEEDS-OWNER', 'Q2', 1)] })

  expect(texts(swept(done, [next], T(2)), T(2))).toEqual(['Q2'])
})

test('a transcript that shows a later POSTED, DONE or UPDATE settles what was held', () => {
  const held = got(got(swept(EMPTY, [listed('a')]), '[a] NEEDS-OWNER: q'), '[a] BLOCKED: b')
  const later = (event: string) => swept(held, [listed('a', { report: { event, body: 'x', at: T(1) } })], T(2))
  const cases: [string, number, number][] = [['POSTED', 0, 0], ['DONE', 0, 0], ['UPDATE', 1, 0], ['NEEDS-OWNER', 1, 1]]
  for (const [event, asked, block] of cases) {
    expect([titles(later(event), T(2)).length, blocked(later(event), T(2)).length], event).toEqual([asked, block])
  }
})

test('the same question heard and swept is one row, and two kinds are two', () => {
  const board = got(swept(EMPTY, [listed('a')]), '[a] NEEDS-OWNER: q')
  const session = listed('a', { questions: [question('NEEDS-OWNER', 'q', -1), question('PAGE-READY', 'p', -20)] })

  expect(texts(swept(board, [session]))).toEqual(['p', 'q'])
})

test('a maybe is drawn also under a busy session, and hidden only by a newer list that was read', () => {
  const session = listed('a', { status: 'busy', asks: [ask('maybe', 'really?', -5)] })
  const list = (min: number | null) => ({
    app: { ...(min === null ? {} : { at: new Date(T(min)).toISOString() }), classes: [{ id: 'q', rows: [{ text: 'row', session: 'a' }] }] },
  })
  const board = swept(EMPTY, [session])

  expect(view(board, NOW).entries[0]).toMatchObject({ label: 'MAYBE', text: 'really?' })
  expect(titles(applyDay(board, list(-1)))).toEqual(['row'])
  expect(titles(applyDay(board, list(-10)))).toEqual(['row', 'a'])
  expect(titles(applyDay(board, list(null)))).toEqual(['row', 'a'])
  expect(titles(applyDay(applyDay(board, list(-1)), { error: 'down' }))).toEqual(['row', 'a'])
})

test('the list of an app hides no question, dialog or block', () => {
  const session = listed('a', {
    status: 'waiting', waitingFor: 'permission', questions: [question('NEEDS-OWNER', 'q', -30)], asks: [ask('blocked', 'b', -30)],
  })
  const list = { app: { at: new Date(NOW).toISOString(), classes: [{ id: 'q', rows: [{ text: 'row', session: 'a' }] }] } }
  const board = applyDay(swept(EMPTY, [session]), list)

  expect([titles(board), blocked(board)]).toEqual([['row', 'a', 'a'], ['a']])
})

test('sessions with no item are counted by the line first, else by the status', () => {
  const posted = { event: 'POSTED', body: 'x', at: T(-1) }
  const sessions = [
    listed('busy', { status: 'busy' }), listed('parked', { status: 'parked' }), listed('waking', { status: 'waking' }),
    listed('posted', { report: posted }), listed('idle'), listed('lined', { status: 'busy' }),
    listed('asking', { questions: [question('NEEDS-OWNER', 'q', -1)] }), listed('stuck', { asks: [ask('blocked', 'b', -1)] }),
  ]
  const board = set(swept(EMPTY, sessions), 'WAITING_ON_OTHERS', NOW, 'lined')

  expect(view(board, NOW).counts).toEqual({ working: 1, waiting: 2, parked: 2, idle: 1 })
  expect(view(board, NOW).groups).toMatchObject({ asking: 'needs', stuck: 'blocked', lined: 'waiting' })
  expect(view(swept(set(EMPTY, 'IDLE', NOW, 'gone'), []), NOW).counts).toEqual({ working: 0, waiting: 0, parked: 0, idle: 0 })
})

test('a handoff and a resume move what is open to the successor', () => {
  const both = [listed('a', { questions: [question('NEEDS-OWNER', 'q', -1)] }), listed('a (2)')]
  const open = set(got(swept(EMPTY, both), '[a] BLOCKED: b'), 'NEEDS_YOU')
  for (const line of ['[a] HANDOFF: -> a (2)', '[a (2)] RESUMED: from a']) {
    // The old transcript still has the question, and does not bring it back.
    const moved = swept(got(open, line), both)
    expect([titles(moved), blocked(moved)], line).toEqual([['a (2)', 'a (2)'], ['a (2)']])
  }
  for (const line of ['[a] HANDOFF: to somebody', '[b (2)] RESUMED: from b']) expect(titles(got(open, line)), line).toEqual(['a', 'a'])
  expect(titles(got(got(open, '[a (2)] RESUMED: from a'), '[a] RESUMED: x'))).toEqual(['a (2)', 'a (2)'])
})

test('what a closed session left open is shown apart, not counted, and marks no tab', () => {
  const w = world(listed('a'))
  const open = set(got(got(w.board, '[a] NEEDS-OWNER: q', T(-8)), '[a] BLOCKED: b', T(-7)), 'NEEDS_YOU', T(-6))
  const v = view(swept(open, []), NOW)

  expect([v.entries, v.blocked, v.groups]).toEqual([[], [], {}])
  expect(v.closed.map(e => [e.text, e.session])).toEqual([['q', null], ['b', null], ['LINE', null]])
  expect(v.empty).toBe(null)
  // It is back, or somebody settled it.
  expect(titles(swept(swept(open, []), [listed('a')], T(1)), T(1))).toEqual(['a', 'a'])
  expect(closed(set(swept(open, []), null))).toEqual([])
})

test('a session is closed only when a list that was read whole and is fresh no longer has it', () => {
  const held = got(world(listed('a')).board, '[a] NEEDS-OWNER: q', T(-8))
  const cases: [string, Board, number][] = [
    ['a sweep that failed', applySweep(swept(held, []), { error: 'boom' }, NOW), 0],
    ['a session that could not be read', swept(held, [], NOW, { unreadable: [42] }), 0],
    ['an old list', swept(held, []), 3],
    ['asked while the list was read', got(swept(world(listed('a')).board, [], T(1)), '[a] NEEDS-OWNER: q', NOW), 1],
    ['asked just under two minutes before the list', swept(got(world(listed('a')).board, '[a] NEEDS-OWNER: q', T(-2) + 1), []), 0],
    ['never listed: it may work outside the project roots', swept(got(EMPTY, '[a] NEEDS-OWNER: q', T(-8)), []), 0],
  ]
  for (const [why, board, at] of cases) {
    expect([titles(board, T(at)), closed(board, T(at))], why).toEqual([['a'], []])
    expect(rows(board, T(at))[0]!.badge, why).toBe('not listed')
  }
  // The edges: asked two minutes before the list, and a list of two minutes ago.
  const edge = swept(got(world(listed('a')).board, '[a] NEEDS-OWNER: q', T(-2)), [])
  expect(closed(edge, T(2))).toEqual([['a', 'q']])
})

test('the first prompt of a successor answers nothing, and what the owner writes there later does', () => {
  const held = got(world(listed('a (2)')).board, '[a (2)] NEEDS-OWNER: q', T(-8))
  const opened = [listed('a (3)', { ownerAt: T(-2) })]
  for (const told of ['[a (2)] HANDOFF: -> a (3)', '[a (3)] RESUMED: from a (2)']) {
    // Listed before its first prompt, or only after it.
    for (const first of [swept(got(held, told, T(-5)), [listed('a (3)')], T(-4)), got(held, told, T(-5))]) {
      const board = swept(swept(first, opened), opened, T(1))
      expect(titles(board, T(1)), told).toEqual(['a (3)'])
      expect(titles(swept(board, [listed('a (3)', { ownerAt: T(5) })], T(6)), T(6)), told).toEqual([])
    }
  }
})

test('a handoff takes no question away when the successor already holds one of its kind', () => {
  // The handoff of the first was not heard; then the second hands off and the third says so.
  const first = got(world(listed('a')).board, '[a] NEEDS-OWNER: q1', T(-9))
  const second = got(swept(first, [listed('a (2)')], T(-8)), '[a (2)] NEEDS-OWNER: q2', T(-7))
  const third = swept(got(second, '[a (2)] HANDOFF: -> a (3)', T(-6)), [listed('a (3)', { ownerAt: T(-5) })], T(-4))
  const board = swept(got(third, '[a (3)] RESUMED: from a (2)', T(-3)), [listed('a (3)', { ownerAt: T(-5) })])

  expect([texts(board), closed(board)]).toEqual([['q2'], [['a', 'q1']]])
})

test('a handoff does not put an old line over a newer one of the successor', () => {
  const both = swept(EMPTY, [listed('a'), listed('a (2)')])
  const lines = (first: number, second: number) => set(set(both, 'WORKING', T(first), 'a'), 'NEEDS_YOU', T(second), 'a (2)')

  expect(titles(got(lines(-9, -5), '[a (2)] RESUMED: from a'))).toEqual(['a (2)'])
  expect(titles(got(lines(-5, -9), '[a (2)] RESUMED: from a'))).toEqual([])
})

test('two sessions with one name are two', () => {
  const two = (first: Partial<Listed>, second: Partial<Listed>) => [listed('a', { id: '1', ...first }), listed('a', { id: '2', ...second })]
  const asked = two({ questions: [question('NEEDS-OWNER', 'first', -9)] }, { questions: [question('NEEDS-OWNER', 'second', -5)] })
  const board = swept(EMPTY, asked)

  expect(texts(board)).toEqual(['first', 'second'])
  expect(texts(got(board, '[a] NEEDS-OWNER: third'))).toEqual(['first', 'second', 'third'])
  // Heard again with the text one of them already has, it is that one.
  expect(texts(got(board, '[a] NEEDS-OWNER: first'))).toEqual(['first', 'second'])
  expect(texts(swept(got(board, '[a] DONE: x'), asked, T(1)), T(1))).toEqual([])
  expect(texts(swept(board, two({ ownerAt: NOW }, { questions: [question('NEEDS-OWNER', 'second', -5)] })))).toEqual(['second'])
  expect(view(swept(EMPTY, two({}, { status: 'busy' })), NOW).counts).toMatchObject({ idle: 1, working: 1 })
})

test('set_rows says which names are not listed, and refuses a wrong row', () => {
  const result = applyRows(swept(EMPTY, [listed('a')]), [{ session: 'a', group: 'IDLE' }, { session: 'b', group: 'IDLE' }], NOW)

  expect(result).toMatchObject({ text: 'Set 2 rows. Not listed: b' })
  const wrong = [[], [{ group: 'IDLE' }], [{ session: 'a', group: 'IDLE', line: 3 }]]
  for (const given of wrong) expect(applyRows(EMPTY, given, NOW)).toHaveProperty('error')
})

test('a line older than what the session did since is marked', () => {
  expect(view(set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU', T(-2)), NOW).entries[0]!.stale).toBe(true)
  expect(view(set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU'), NOW).entries[0]!.stale).toBe(false)
})

test('which text is a report', () => {
  const cases: [string, string[]][] = [
    ['[a] NEEDS-OWNER: x', ['a']],
    ['[bridge] [a] NEEDS OWNER: x', ['a']],
    ['[a] NEEDS-OWNER: x\n[b] PAGE-READY: y', ['a', 'b']],
    ['note\n[a] NEEDS-OWNER: x', []],
    ['[a] NOT-AN-EVENT: x', []],
    ['[a] needs-owner: x', []],
    ['', []],
    ['<cross-session-message from="uds:/x" from-name="c">\n[a] NEEDS-OWNER: x\n</cross-session-message>', ['c']],
  ]
  for (const [text, names] of cases) expect(titles(got(EMPTY, text)), text).toEqual(names)
})

test('what was not read, and what has no window, is named', () => {
  const board = swept(EMPTY, [listed('a'), listed('p', { status: 'parked' })], NOW, { unreadable: [7], detached: ['a', 'p'] })

  expect(view(board, NOW).notices).toEqual(['Not read: the live session with pid 7'])
  expect(view(board, NOW).detached).toEqual(['a'])
})

test('what a session said that could not be read is named', () => {
  const sessions = [listed('a', { partial: true }), listed('b', { text: null }), listed('c'), listed('d', {
    text: null, report: { event: 'DONE', body: 'x', at: NOW },
  })]

  expect(view(swept(EMPTY, sessions), NOW).notices).toEqual(['Not read, or nothing said yet: a, b'])
})

test('rows of an app that cannot be read are named', () => {
  const quick = { id: 'quick', rows: [{ text: 'ok' }, { title: 'no' }, null] }
  const app = { classes: [quick, { id: 'waiting', rows: [{}] }, { id: 'x', rows: 'no' }] }

  expect(view(applyDay(EMPTY, { app }), NOW).notices).toContain('Rows of the day list that could not be read: 4')
  expect(view(applyDay(EMPTY, { app: { classes: [{ id: 'empty' }] } }), NOW).notices).toEqual([])
})

test('a list of an app that says it has nothing to count gives its reason', () => {
  const day = { isApp: true, items: [], waiting: 0, unread: 0, lines: [], unavailable: [], at: null, notice: 'no sweep yet' }

  expect(view({ ...EMPTY, day }, NOW).notices).toContain('no sweep yet')
})

test('ages', () => {
  const ages = [null, NOW + MIN, NOW - 59 * MIN, NOW - 60 * MIN].map(at => age(at, NOW))
  expect(ages).toEqual(['', '0 min ago', '59 min ago', '1 h ago'])
})

test('settling takes only what came before it, and a later sweep cannot lower it', () => {
  const session = (ownerAt: number) => listed('a', { ownerAt: T(ownerAt), questions: [question('NEEDS-OWNER', 'q', -5)] })
  const heard = got(swept(EMPTY, [listed('a')]), '[a] NEEDS-OWNER: q')
  expect(texts(swept(heard, [listed('a', { ownerAt: T(-8) })]))).toEqual(['q'])
  const done = got(swept(EMPTY, [session(-8)]), '[a] DONE: x')

  expect(texts(swept(done, [session(-8)], T(1)), T(1))).toEqual([])
})

test('an older question of the sweep does not replace a newer one heard', () => {
  const board = got(swept(EMPTY, [listed('a')]), '[a] NEEDS-OWNER: newer')

  expect(texts(swept(board, [listed('a', { questions: [question('NEEDS-OWNER', 'older', -5)] })]))).toEqual(['newer'])
})

test('what the owner wrote in one of two sessions settles nothing of the other', () => {
  const asking = listed('a', { id: '1', questions: [question('NEEDS-OWNER', 'open', -5)] })
  const answered = listed('a', { id: '2', ownerAt: NOW })
  for (const sessions of [[asking, answered], [answered, asking]]) {
    expect(texts(swept(EMPTY, sessions))).toEqual(['open'])
    expect(texts(swept(got(swept(EMPTY, [listed('a')]), '[a] PAGE-READY: heard', T(-9)), sessions))).toEqual(['heard', 'open'])
  }
})
