// The pure rules of the pane: the pane is a union of items, and each item goes only by its own settling.
import { expect, test } from 'claude-code/testing'

import { EMPTY, age, applyDay, applyReport, applyRows, applyStatus, applySweep, keptOf, restore, view } from '../../hooks/pane/board'
import type { Entry } from '../../hooks/pane/board'
import type { Board, Listed } from '../../types'
import { linkLabel, shorten, wrapItems } from '../../hooks/pane/text'
import { EVENTS, NOW, ownDay } from './world'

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
const said = (e: Entry) => e.parts.map(p => p.text)
const texts = (board: Board, at = NOW) => view(board, at).entries.flatMap(said)
const closed = (board: Board, at = NOW) => view(board, at).closed.map(e => [e.title, ...said(e)])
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
  line: e => said(e).includes('LINE'),
  // Under a newer line its own words are not drawn; the row is there and keeps its kind.
  question: e => said(e).includes('Q') || (['decision', 'closed'].includes(e.kind) && said(e).includes('LINE')),
  page: e => said(e).includes('Q') || (['page', 'closed'].includes(e.kind) && said(e).includes('LINE')),
  dialog: e => e.badge === 'permission',
  parkError: e => e.parts.some(p => p.label === 'Park error'),
  block: e => said(e).includes('BLOCK'),
  maybe: e => e.parts.some(p => p.label === 'Maybe'),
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
  line: ['set_rows WORKING', 'set_rows null', 'the owner wrote there'],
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
    const drawn = [...texts(later(event), T(2)), ...view(later(event), T(2)).blocked.flatMap(said)]
    expect(['q', 'b'].map(t => Number(drawn.includes(t))), event).toEqual([asked, block])
  }
})

test('the same question heard and swept is one, and two kinds are two texts of one row', () => {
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

  expect(view(board, NOW).entries[0]).toMatchObject({ parts: [{ label: 'Maybe', text: 'really?' }] })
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

  expect([titles(board), blocked(board)]).toEqual([['row', 'a'], []])
  expect(view(board, NOW).entries[1]).toMatchObject({ badge: 'permission', parts: [{ text: 'q' }, { label: 'Blocked', text: 'b' }] })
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
    expect([titles(moved), blocked(moved)], line).toEqual([['a (2)'], []])
    expect(texts(moved), line).toEqual(['LINE', 'b'])
  }
  for (const line of ['[a] HANDOFF: to somebody', '[b (2)] RESUMED: from b']) expect(titles(got(open, line)), line).toEqual(['a'])
  expect(titles(got(got(open, '[a (2)] RESUMED: from a'), '[a] RESUMED: x'))).toEqual(['a (2)'])
})

test('what a closed session left open is shown apart, not counted, and marks no tab', () => {
  const w = world(listed('a'))
  const open = set(got(got(w.board, '[a] NEEDS-OWNER: q', T(-8)), '[a] BLOCKED: b', T(-7)), 'NEEDS_YOU', T(-6))
  const v = view(swept(open, []), NOW)

  expect([v.entries, v.blocked, v.groups]).toEqual([[], [], {}])
  expect(v.closed.map(e => [said(e), e.session])).toEqual([[['LINE', 'b'], null]])
  expect(v.empty).toBe(null)
  // It is back, or somebody settled it.
  expect(titles(swept(swept(open, []), [listed('a')], T(1)), T(1))).toEqual(['a'])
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

  // One kind goes and the other stays.
  const kinds = got(got(got(EMPTY, '[a] NEEDS-OWNER: q', T(-9)), '[a] PAGE-READY: p', T(-8)), '[a (2)] PAGE-READY: p2', T(-7))
  expect(texts(got(kinds, '[a] HANDOFF: -> a (2)', T(-5))).sort()).toEqual(['p', 'p2', 'q'])
  // So with two sessions of the old name.
  const two = ['1', '2'].map(id => listed('a', { id, questions: [question('NEEDS-OWNER', `q${id}`, -9)] }))
  expect(texts(got(swept(EMPTY, two), '[a] HANDOFF: -> a (2)')).sort()).toEqual(['q1', 'q2'])
  // A question of one of them that was heard and read is one, and goes whole.
  const once = got(swept(EMPTY, [two[0]!, listed('a', { id: '2' })]), '[a] NEEDS-OWNER: q1', T(-8))
  expect(rows(got(once, '[a] HANDOFF: -> a (2)')).map(e => [e.title, ...said(e)])).toEqual([['a (2)', 'q1']])
})

test('a handoff does not put an old line over a newer one of the successor, nor one that is only counted over what waits on the owner', () => {
  const both = swept(EMPTY, [listed('a'), listed('a (2)')])
  const lines = (first: number, second: number) => set(set(both, 'WORKING', T(first), 'a'), 'NEEDS_YOU', T(second), 'a (2)')

  expect(titles(got(lines(-9, -5), '[a (2)] RESUMED: from a'))).toEqual(['a (2)'])
  expect(titles(got(lines(-5, -9), '[a (2)] RESUMED: from a'))).toEqual(['a (2)'])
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

test('a session is one row, whose text is the line of the coordinator and what came after it', () => {
  const asked = swept(EMPTY, [listed('a', { questions: [question('PAGE-READY', 'page', -30), question('NEEDS-OWNER', 'go', -20)] })])
  const kinds = (board: Board) => view(board, NOW).entries.map(e => [e.kind, e.at, said(e)])

  expect(kinds(asked)).toEqual([['decision', T(-30), ['page', 'go']]])
  expect(kinds(set(asked, 'NEEDS_YOU', T(-25)))).toEqual([['decision', T(-30), ['LINE', 'go']]])
  expect(kinds(set(asked, 'NEEDS_YOU', T(-20)))).toEqual([['decision', T(-30), ['LINE']]])
  // A line with no words covers nothing.
  expect(kinds(set(asked, 'NEEDS_YOU', T(-5), 'a', ''))).toEqual([['decision', T(-30), ['page', 'go']]])
  const page = swept(EMPTY, [listed('a', { questions: [question('PAGE-READY', 'page', -30)] })])
  expect(kinds(set(page, 'NEEDS_YOU'))).toEqual([['page', T(-30), ['LINE']]])
  expect(kinds(set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU'))).toEqual([['decision', NOW, ['LINE']]])
})

test('a line goes when the owner writes in that session, not with the prompt that opened a successor', () => {
  const lined = (at: number) => set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU', T(at))
  const wrote = (at: number, name = 'a') => [listed(name, { ownerAt: T(at) })]
  expect(titles(swept(lined(-5), wrote(-5)))).toEqual([])
  expect(titles(swept(lined(-5), wrote(-6)))).toEqual(['a'])
  // Two sessions have the name: whose line it is cannot be told.
  expect(titles(swept(lined(-5), [listed('a', { id: '1', ownerAt: NOW }), listed('a', { id: '2' })]))).toEqual(['a'])

  const moved = got(lined(-5), '[a (2)] RESUMED: from a')
  const opened = swept(swept(moved, wrote(-3, 'a (2)')), wrote(-3, 'a (2)'))
  expect(titles(opened)).toEqual(['a (2)'])
  expect(titles(swept(opened, wrote(-1, 'a (2)')))).toEqual([])
})

test('a line of the tracker that starts with the name of a session is of its row', () => {
  const row = (text: string, at: number | null = null) => ({ where: 'tracker', url: '', at, text: JSON.stringify(text) })
  const board = (...rows: unknown[]) => applyDay(swept(EMPTY, [listed('a'), listed('a: b'), listed('c')]), { rows, unavailable: [] })
  const got = (b: Board) => view(b, NOW).entries.map(e => [e.title, e.kind, e.session, said(e)])

  // The longest name wins, and a text that only starts like one is a note.
  expect(got(board(row('a: b: say "yes"', T(-9))))).toEqual([['a: b', 'decision', 'a: b', ['say "yes"']]])
  expect(got(board(row('ab: x'), row('buy ink')))).toEqual([['ab: x', 'note', null, []], ['buy ink', 'note', null, []]])
  expect(view(board(row('c: x')), NOW).counts.idle).toBe(2)
  // What settles a question settles the older note of that session; one with no time stays.
  const worked = (at: number | null) => titles(set(board(row('c: x', at)), 'WORKING', T(-5), 'c'))
  expect([T(-5), T(-4), null].map(worked)).toEqual([[], ['c'], ['c']])
  // Under a line of the coordinator: the older one is covered; one with no time may be newer.
  const lined = (at: number | null) => set(board(row('c: note', at)), 'NEEDS_YOU', T(-5), 'c')
  expect([T(-9), null, T(-1)].map(at => texts(lined(at)))).toEqual([['LINE'], ['LINE', 'note'], ['LINE', 'note']])
})

test('a note of a session: a handoff hides none, an answered one stays away, and an unlisted session is one row too', () => {
  const noted = (board: Board, text: string, at: number | null) => applyDay(board, { rows: [{ where: 'tracker', url: '', at, text: JSON.stringify(text) }], unavailable: [] })
  const both = [listed('a', { questions: [question('NEEDS-OWNER', 'q', -9)] }), listed('a (2)')]
  expect(texts(got(noted(swept(EMPTY, both), 'a: other', T(-8)), '[a] HANDOFF: -> a (2)')).sort()).toEqual(['other', 'q'])

  const answered = noted(swept(EMPTY, [listed('c', { ownerAt: T(-5) })]), 'c: x', T(-8))
  for (const board of [answered, swept(answered, [])]) expect(rows(board)).toEqual([])
  expect(closed(swept(noted(swept(EMPTY, [listed('c')]), 'c: x', T(-8)), []))).toEqual([['c', 'x']])

  const away = noted(swept(EMPTY, []), 'e: x', T(-8))
  expect(titles(set(away, 'NEEDS_YOU', NOW, 'e'))).toEqual(['e'])
  expect(view(set(away, 'WORKING', T(-9), 'e'), NOW).groups).toEqual({ e: 'needs' })
  expect(titles(set(away, 'WORKING', NOW, 'e'))).toEqual([])
})

test('what a handoff brings is not covered by a line the successor had, and a new line keeps the opening prompt from settling it', () => {
  const both = [listed('a', { questions: [question('NEEDS-OWNER', 'q', -9)] }), listed('a (2)')]
  const own = set(swept(EMPTY, both), 'NEEDS_YOU', T(-5), 'a (2)', 'say hi')
  const moved = got(own, '[a (2)] RESUMED: from a', T(-4))
  expect(texts(moved)).toEqual(['say hi', 'q'])
  expect(texts(set(moved, 'NEEDS_YOU', T(-3), 'a (2)', 'both'))).toEqual(['both'])
  // The line came with the question it stands for.
  expect(texts(got(set(swept(EMPTY, both), 'NEEDS_YOU', T(-5)), '[a (2)] RESUMED: from a', T(-4)))).toEqual(['LINE'])

  // Nor does the line it brings cover what the successor asked by itself.
  const asked = got(swept(EMPTY, [listed('a'), listed('a (2)')]), '[a (2)] NEEDS-OWNER: q2', T(-9))
  expect(texts(got(set(asked, 'NEEDS_YOU', T(-7)), '[a (2)] RESUMED: from a', T(-5)))).toEqual(['LINE', 'q2'])
  // Nor does a second handoff, or a third, make it cover that question. A line set later does.
  const second = got(got(set(asked, 'NEEDS_YOU', T(-7)), '[a (2)] RESUMED: from a', T(-5)), '[a (2)] HANDOFF: -> a (3)', T(-4))
  expect(texts(second)).toEqual(['LINE', 'q2'])
  expect(texts(got(second, '[a (4)] RESUMED: from a (3)', T(-3)))).toEqual(['LINE', 'q2'])
  expect(texts(set(second, 'NEEDS_YOU', T(-3), 'a (3)', 'both'))).toEqual(['both'])
  // A line that comes in a later move than the question does not stand for it.
  const late = got(set(got(EMPTY, '[a (2)] NEEDS-OWNER: q', T(-9)), 'NEEDS_YOU', T(-7)), '[a (2)] HANDOFF: -> a (3)', T(-5))
  expect(texts(got(late, '[a (3)] RESUMED: from a (2)', T(-4)))).toEqual(['LINE', 'q'])
  expect(texts(got(late, '[a (3)] RESUMED: from a (2)', T(-5)))).toEqual(['LINE', 'q'])
  // What the line did stand for stays under it through both.
  const old = got(set(got(EMPTY, '[a] NEEDS-OWNER: q', T(-9)), 'NEEDS_YOU', T(-7)), '[a] HANDOFF: -> a (2)', T(-5))
  expect(texts(got(old, '[a (2)] HANDOFF: -> a (3)', T(-4)))).toEqual(['LINE'])

  // The opening prompt is seen once, also under a line that is only counted.
  const working = got(set(swept(EMPTY, [listed('a')]), 'WORKING', T(-20)), '[a (2)] RESUMED: from a', T(-19))
  const opened = set(swept(working, [listed('a (2)', { ownerAt: T(-18) })], T(-17)), 'NEEDS_YOU', T(-3), 'a (2)')
  expect(titles(swept(opened, [listed('a (2)', { ownerAt: T(-2) })]))).toEqual([])

  const lined = got(set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU', T(-9)), '[a] HANDOFF: -> a (2)', T(-8))
  const reworded = set(lined, 'NEEDS_YOU', T(-7), 'a (2)')
  expect(titles(swept(reworded, [listed('a (2)', { ownerAt: T(-5) })]))).toEqual(['a (2)'])
})

test('one session is one row after another of its name closed, and when it closes itself', () => {
  const first = listed('a', { id: '1', questions: [question('NEEDS-OWNER', 'q', -9)] })
  const alone = swept(swept(EMPTY, [first, listed('a', { id: '2' })], T(-1)), [{ ...first, status: 'waiting', waitingFor: 'permission' }])
  expect(view(alone, NOW).entries).toMatchObject([{ title: 'a', badge: 'permission', parts: [{ text: 'q' }] }])
  expect(texts(set(alone, 'NEEDS_YOU'))).toEqual(['LINE'])

  // The one that asked is the one that closed: whose it was cannot be told from the one that is left, so it stays there.
  const other = swept(swept(EMPTY, [first, listed('a', { id: '2' })], T(-1)), [listed('a', { id: '2' })])
  expect([texts(other), view(other, NOW).counts.idle, view(other, NOW).groups]).toEqual([['q'], 0, { a: 'needs' }])
  // Both asked, one of them heard too, and it closes: nothing that is open goes.
  const second = listed('a', { id: '2', questions: [question('NEEDS-OWNER', 'third', -3)] })
  const both = got(swept(EMPTY, [first, second], T(-1)), '[a] NEEDS-OWNER: third', T(-1))
  expect(texts(swept(both, [first]))).toEqual(['q', 'third'])

  // It asks the same again after a line: that is newer than the line.
  const again = got(set(swept(alone, [first]), 'NEEDS_YOU', T(-7)), '[a] NEEDS-OWNER: q', T(-5))
  expect(texts(again)).toEqual(['LINE', 'q'])
  expect(texts(got(again, '[a] HANDOFF: -> a (2)', T(-4)))).toEqual(['LINE', 'q'])

  const gone = swept(set(ITEMS.question().board, 'NEEDS_YOU', T(-1)), [])
  expect([texts(gone), closed(gone)]).toEqual([['LINE'], []])
  expect([texts(swept(gone, [], T(2)), T(2)), closed(swept(gone, [], T(2)), T(2))]).toEqual([[], [['a', 'LINE']]])
})

test('entries are in sections: decisions, pages, pull requests, notes; the classes of an app come first', () => {
  const sessions = [listed('p', { questions: [question('PAGE-READY', 'p', -90)] }), listed('d', { questions: [question('NEEDS-OWNER', 'd', -5)] })]
  const rows = [{ where: 'tracker', url: '', at: null, text: '"n"' }, { where: 'shop#7', url: 'https://example.test/7', at: T(-99), text: 'asked' }]
  const sections = (b: Board) => view(b, NOW).sections.map(s => [s.title, s.entries.map(e => e.title)])

  expect(sections(applyDay(swept(EMPTY, sessions), { rows, unavailable: [] }))).toEqual([
    ['Your decision', ['d']], ['Page to read', ['p']], ['Pull request', ['shop#7']], ['Note', ['n']],
  ])
  const app = { classes: [{ id: 'x', label: 'Soon', rows: [{ text: '1' }, { text: '2' }] }, { id: 'y', rows: [{ text: '3' }] }] }
  expect(sections(applyDay(swept(EMPTY, sessions), { app }))).toEqual([['Soon', ['1', '2']], ['y', ['3']], ['Your decision', ['d']], ['Page to read', ['p']]])
})

test('a path is drawn as its file name', () => {
  const cases: [string, string][] = [
    ['open: /home/robin/acme/.context/a-b.html.', 'open: a-b.html.'],
    ['(.context/reports/x.html) is open', '(x.html) is open'],
    ['~/notes/today', 'today'],
    ['docs/plans/x.md', 'x.md'],
    ['see http://localhost:3150/a/b.html', 'see http://localhost:3150/a/b.html'],
    ['AC-1/2/3 and/or 1/2, /restart, a / b, /', 'AC-1/2/3 and/or 1/2, /restart, a / b, /'],
    ['folder /home/robin/acme/', 'folder acme/'],
    ['React/Vue/Next.js, 10/20/30.5, ~3/4', 'React/Vue/Next.js, 10/20/30.5, ~3/4'],
    ['/a/b.html,/a/c.html GET /api/v1/users example.com/docs/x.html', '/a/b.html,/a/c.html GET /api/v1/users example.com/docs/x.html'],
    ['[page](/home/r/x.html) /api/v1/users.json /home/page', '[page](/home/r/x.html) /api/v1/users.json /home/page'],
    ['/acme/x.md .context/a/b.json', 'x.md b.json'],
    ['.'.repeat(40_000) + 'x/', '.'.repeat(40_000) + 'x/'],
  ]
  for (const [given, want] of cases) expect(shorten(given), given).toBe(want)
  expect(texts(got(swept(EMPTY, [listed('a')]), '[a] PAGE-READY: /home/robin/x.html'))).toEqual(['x.html'])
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
  const ages = [null, NOW + MIN, NOW - 59 * MIN, NOW - 60 * MIN, NOW - 48 * 60 * MIN + 1, NOW - 48 * 60 * MIN].map(at => age(at, NOW))
  expect(ages).toEqual(['', '0 min ago', '59 min ago', '1 h ago', '47 h ago', '2 d ago'])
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
    expect(texts(swept(got(swept(EMPTY, [listed('a')]), '[a] PAGE-READY: heard', T(-9)), sessions))).toEqual(['open', 'heard'])
  }
})

test('a board that a sweep has filled is newer than the kept one; an empty one starts from it', () => {
  const w = ITEMS.line()
  const kept = keptOf(w.board)
  const later = set(w.board, 'PARKED', T(-1))

  expect(restore(later, kept)).toEqual(later)
  // Settled since: a reload of the plugin does not bring it back.
  const asked = ITEMS.page().board
  const done = got(asked, '[a] DONE: x', T(-1))
  expect(restore(done, keptOf(asked))).toEqual(done)
  expect(restore(EMPTY, kept)).toEqual({ ...EMPTY, ...kept })
  expect(restore(EMPTY, null)).toEqual(EMPTY)
  // Heard while the kept one was read.
  expect(texts(restore(got(EMPTY, '[b] NEEDS-OWNER: early'), kept)).sort()).toEqual(['LINE', 'early'])
})

test('what was settled before the kept board came back stays settled, and its other marks stay', () => {
  const asked = got(set(EMPTY, 'PARKED', T(-20)), '[a] PAGE-READY: Q', T(-10))
  const back = restore(got(EMPTY, '[a] DONE: x', T(-1)), keptOf(asked))

  expect(back.held).toEqual({})
  expect(back.marks.a).toEqual({ maybe: T(-20), question: T(-1), note: T(-1), block: T(-1) })
})

// ---- drawn once: in the list of the day, or in the row of the session ----

/** A day command read `min` minutes from NOW, with one row of session `a` for each time in `asked`; null for a row that says none. */
const listOf = (board: Board, asked: (number | null)[], min: number | null = 0, name = 'a') =>
  applyDay(board, {
    app: {
      ...(min === null ? {} : { at: new Date(T(min)).toISOString() }),
      classes: [{ id: 'q', rows: asked.map((at, i) => ({ text: `row ${i}`, session: name, ...(at === null ? {} : { asked: new Date(at).toISOString() }) })) }],
    },
  })
const isDrawn = (board: Board) => view(board, NOW).entries.some(e => e.kind !== 'app' && e.title === 'a')
const asking = (questions: Listed['questions'], more: Partial<Listed> = {}) => swept(EMPTY, [listed('a', { questions, ...more })])
const oneQuestion = [question('NEEDS-OWNER', 'q', -10)]

test('a question that a row of the list stands for is drawn there alone, told by when it was asked', () => {
  const one = asking(oneQuestion)
  expect(isDrawn(listOf(one, [T(-10)]))).toBe(false)
  // Heard later than it was written, or the other way round.
  expect([T(-8) - 1, T(-8), T(-12) + 1, T(-12)].map(at => isDrawn(listOf(one, [at])))).toEqual([false, true, false, true])
  // A new question of the same kind takes the place of the one in the list.
  const after = (ms: number) => listOf(asking([{ ...oneQuestion[0]!, at: T(-2) + ms }]), [T(-2.5)], -2)
  expect([0, 1].map(ms => isDrawn(after(ms)))).toEqual([false, true])
  // A row of the session about anything else hides nothing.
  expect(isDrawn(listOf(one, [null]))).toBe(true)
  expect(isDrawn(listOf(one, [T(-60), null, null]))).toBe(true)
  expect(isDrawn(listOf(one, [T(-10)], 0, 'b'))).toBe(true)
  expect(isDrawn(listOf(one, []))).toBe(true)
  // A time that the sweep could not tell may be of anything.
  expect(isDrawn(listOf(asking([{ ...oneQuestion[0]!, at: null }]), [T(-10), 0]))).toBe(true)
  const given = (asked: unknown) => applyDay(one, { app: { at: new Date(NOW).toISOString(), classes: [{ id: 'q', rows: [{ text: 'x', where: 'a', asked }] }] } })
  expect([T(-10), 'soon', '', NaN, {}].map(asked => isDrawn(given(asked)))).toEqual([false, true, true, true, true])
})

test('each question needs a row of its own', () => {
  const two = asking([question('NEEDS-OWNER', 'price?', -10), question('PAGE-READY', 'page', -9)])
  expect([[T(-10), T(-9)], [T(-9), T(-10)], [T(-10)], [T(-9)], [T(-10), null]].map(asked => isDrawn(listOf(two, asked))))
    .toEqual([false, false, true, true, true])
  // The line of the coordinator over them takes none away.
  const lined = set(two, 'NEEDS_YOU', T(-5))
  expect([[T(-10), T(-9)], [T(-9)]].map(asked => isDrawn(listOf(lined, asked)))).toEqual([false, true])
})

test('a line of the coordinator goes with the question under it, and stays alone, beside it or after the list', () => {
  const lined = (min: number) => set(asking(oneQuestion), 'NEEDS_YOU', T(min))
  expect([-5, 0, 0.001, -11].map(min => isDrawn(listOf(lined(min), [T(-10)])))).toEqual([false, false, true, true])
  expect(isDrawn(listOf(set(swept(EMPTY, [listed('a')]), 'NEEDS_YOU', T(-5)), [T(-5)]))).toBe(true)
  expect(isDrawn(listOf(set(asking(oneQuestion), 'NEEDS_YOU', T(-5), 'a', ''), [T(-10)]))).toBe(false)
})

test('a row with a block, a dialog, a park error or a maybe is drawn, whatever the list names', () => {
  const cases: [string, Partial<Listed>][] = [
    ['a block', { asks: [ask('blocked', 'b', -10)] }],
    ['a dialog', { status: 'waiting', waitingFor: 'permission' }],
    ['a park error', { status: 'parked', error: 'boom' }],
    ['a maybe as new as the list', { asks: [ask('maybe', 'really?', 0)] }],
  ]
  for (const [why, more] of cases) expect(isDrawn(listOf(asking(oneQuestion, more), [T(-10), T(-10), 0])), why).toBe(true)
})

test('without a day command that was read and says when, and with two sessions of the name, the row is drawn', () => {
  const list = listOf(asking(oneQuestion), [T(-10)])
  expect(isDrawn(list)).toBe(false)
  expect(isDrawn(listOf(asking(oneQuestion), [T(-10)], null))).toBe(true)
  expect(isDrawn(applyDay(list, { error: 'down' }))).toBe(true)
  expect(isDrawn(applyDay(list, ownDay()))).toBe(true)
  const two = swept(EMPTY, [listed('a', { id: '1', questions: oneQuestion }), listed('a', { id: '2' })])
  expect(isDrawn(listOf(two, [T(-10), T(-10)]))).toBe(true)
})

test('a row that the list takes keeps its mark on the tab, leaves the count, and comes back when the session closes', () => {
  const board = listOf(asking(oneQuestion), [T(-10)])

  expect(view(board, NOW).groups).toEqual({ a: 'needs' })
  expect(view(board, NOW).counts.idle).toBe(0)
  expect(titles(board)).toEqual(['row 0'])
  expect(closed(swept(board, [], T(3)), T(3))).toEqual([['a', 'q']])
})

// ---- the heading and the classes ----

const day = (classes: unknown[], board: Board = EMPTY) => applyDay(board, { app: { classes } })

test('the heading counts all that waits, and adds the minutes of the rows that have them', () => {
  const row = (text: string, minutes?: unknown) => ({ text, ...(minutes === undefined ? {} : { minutes }) })
  const now = (board: Board) => view(board, NOW).now

  expect(now(day([{ id: 'x', rows: [row('1')] }]))).toBe('NOW · 1 thing waits on you')
  expect(now(day([{ id: 'x', rows: [row('1', 5), row('2', '7')] }, { id: 'y', rows: [row('3', 16)] }]))).toBe('NOW · 3 things wait on you · about 21 min')
  expect(now(day([{ id: 'x', rows: [row('1', 5)] }], asking(oneQuestion)))).toBe('NOW · 2 things wait on you · about 5 min')
  expect(now(asking(oneQuestion))).toBe('NOW · 1 thing waits on you')
  expect(now(day([{ id: 'x', rows: [row('1', 0.1), row('2', 1.2)] }]))).toBe('NOW · 2 things wait on you · about 1 min')
  for (const board of [EMPTY, day([]), asking([], { asks: [ask('blocked', 'b', -1)] }), day([{ id: 'waiting', rows: [row('w', 3)] }])]) {
    expect(now(board)).toBe(null)
  }
})

test('a class has its name and gloss as written, an empty one none, and two glosses are two classes', () => {
  const classes = [
    { id: 'a', label: 'Blocks someone', gloss: 'a person waits on you', rows: [{ text: '1' }] },
    { id: 'b', label: 'Empty', gloss: 'nothing', rows: [] },
    { id: 'c', label: 'Quick', rows: [{ text: '2' }] },
    { id: 'd', label: 'Quick', gloss: 7, rows: [{ text: '3' }] },
    { id: 'e', label: 'Quick', gloss: 'a read', rows: [{ text: '4' }] },
  ]

  expect(view(day(classes), NOW).sections.map(s => [s.title, s.gloss, s.entries.length]))
    .toEqual([['Blocks someone', 'a person waits on you', 1], ['Quick', null, 2], ['Quick', 'a read', 1]])
})

// ---- the status block ----

const status = (answer: unknown, board: Board = EMPTY) => applyStatus(board, answer).status!

test('what a status command prints: rows of texts, with only the colours that are allowed', () => {
  const colors = ['error', 'warning', 'success', 'suggestion', 'dim', 'Error', 'red', '', 3]
  const got = status({
    title: 'TODAY', at: '2026-01-05T11:54:00Z',
    rows: [
      { label: 'Tickets', items: ['In progress 5', ...colors.map(color => ({ text: 'c', color }))] },
      { label: 'Empty', items: [] },
      { label: 'Nothing said', items: ['', '  ', 4, null, {}, { text: 9 }] },
      { label: 'No list', items: 'x' },
      null,
      'row',
      { items: [{ text: 'a\u001b[31m\u202eb' }] },
    ],
  })

  expect(got).toMatchObject({ title: 'TODAY', at: NOW - 6 * MIN, error: null })
  expect(got.rows.map(r => r.label)).toEqual(['Tickets', ''])
  expect(got.rows[0]!.items.map(i => i.color)).toEqual([null, 'error', 'warning', 'success', 'suggestion', 'dim', null, null, null, null])
  expect(got.rows[1]!.items[0]!.text).toBe('a [31m b')
})

test('a status with no title or time, and one that cannot be read', () => {
  for (const error of [null, '']) expect(status({ error, rows: [{ label: 'x', items: ['1'] }] })).toMatchObject({ error: null, rows: [{ label: 'x' }] })
  expect(status({ rows: [], title: ' ', at: 'soon' })).toEqual({ title: 'STATUS', at: null, rows: [], error: null })
  const cases: [unknown, string][] = [
    [{ error: 'boom' }, 'boom'], [{ error: 'boom', rows: [] }, 'boom'], [{ rows: 'x' }, 'status_command printed no rows'],
    [{}, 'status_command printed no rows'], [null, 'status_command printed no rows'], ['text', 'status_command printed no rows'],
  ]
  for (const [answer, error] of cases) expect(status(answer), String(error)).toEqual({ title: 'STATUS', at: null, rows: [], error })
  const good = applyStatus(EMPTY, { title: 'TODAY', at: '2026-01-05T11:54:00Z', rows: [{ label: 'x', items: ['1'] }] })
  const failed = applyStatus(good, { error: 'down' })
  expect(failed.status).toEqual({ title: 'TODAY', at: null, rows: [], error: 'down' })
  expect(status({ error: 'still down' }, failed).title).toBe('TODAY')
  expect(restore(failed, null).status).toEqual(failed.status)
})

test('items break between items only', () => {
  const broken = (width: number, ...texts: string[]) => wrapItems(texts.map(text => ({ text })), width).map(l => l.map(i => i.text))

  expect(broken(9, 'abc', 'def')).toEqual([['abc', 'def']])
  expect(broken(8, 'abc', 'def')).toEqual([['abc'], ['def']])
  expect(broken(9, 'a', 'b', 'c', 'd')).toEqual([['a', 'b', 'c'], ['d']])
  expect(broken(5, 'a', 'much too wide', 'b', 'c')).toEqual([['a'], ['much too wide'], ['b', 'c']])
  expect(broken(5)).toEqual([])
})

test('the short label of a link', () => {
  const cases: [string, string][] = [
    ['https://github.com/acme/shop/pull/40', 'shop#40'],
    ['https://github.com/acme/shop/issues/7/', 'shop#7'],
    ['https://github.com/acme/shop/pull/40#issuecomment-1', 'shop#40'],
    ['https://github.com/acme/shop/pull/40/files', 'github.com/acme/shop/pull/40/files'],
    ['https://github.com/acme/shop/pulls/40', 'github.com/acme/shop/pulls/40'],
    ['https://example.test/acme/shop/pull/40', 'example.test/acme/shop/pull/40'],
    ['https://example.test/', 'example.test'],
    [`https://${'h'.repeat(40)}.test/`, `${'h'.repeat(40)}.test`],
    ['http://localhost:3150/p?x=1', 'localhost:3150/p'],
    [`https://example.test/${'a'.repeat(27)}`, `example.test/${'a'.repeat(27)}`],
    [`https://example.test/${'a'.repeat(28)}`, `example.test/…/${'a'.repeat(28)}`],
    ['https://example.test/one/two/three/four/five/page.html', 'example.test/…/page.html'],
    [`https://example.test/${'a'.repeat(90)}`, `example.test/…/${'a'.repeat(44)}…`],
  ]
  for (const [href, label] of cases) expect(linkLabel(href), href).toBe(label)
})
