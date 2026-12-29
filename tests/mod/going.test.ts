// How each session goes, for a profile that asks for a row for each: the last thing said, what is missing, whether it can be closed.
import { expect, test } from 'claude-code/testing'

import { EMPTY, applyDay, applyRows, applySweep, view } from '../../hooks/pane/board'
import type { Board, Listed } from '../../types'
import { EVENTS, NOW, ownDay, screen, session, start, swept, world } from './world'

const MIN = 60_000
const T = (min: number) => NOW + min * MIN
const listed = (more: Record<string, unknown> = {}) => session('a', { text: 'Words.', textAt: T(-60), ...more }) as unknown as Listed
const report = (event: string, min: number, body = `${event} body`) => ({ report: { event, body, at: T(min) } })
const board = (s: Listed) => applySweep(EMPTY, { sessions: [s], detached: [], unreadable: [] }, NOW)
const set = (b: Board, group: string, min: number, more: Record<string, unknown> = { line: 'LINE' }) =>
  (applyRows(b, [{ session: 'a', group, ...more }], T(min)) as { board: Board }).board
const only = (b: Board) => {
  const going = view(b, NOW).going
  expect(going).toHaveLength(1)
  expect(going[0]!.rows).toHaveLength(1)
  return { group: going[0]!.group, ...going[0]!.rows[0]! }
}

test('the last thing said is the newest of the line, the report and the words of a later turn', () => {
  const said = (b: Board) => [only(b).text, only(b).at]
  expect(said(board(listed()))).toEqual(['Words.', T(-60)])
  expect(said(board(listed(report('UPDATE', -90))))).toEqual(['Words.', T(-60)])
  expect(said(board(listed(report('UPDATE', -70))))).toEqual(['UPDATE body', T(-70)]) // ten minutes: the words of its turn
  expect(said(board(listed({ ...report('UPDATE', -70), textAt: T(-60) + 1 })))).toEqual(['Words.', T(-60) + 1])
  expect(said(set(board(listed(report('UPDATE', -20))), 'WORKING', -20))).toEqual(['LINE', T(-20)])
  expect(said(set(board(listed(report('UPDATE', -20))), 'WORKING', -21))).toEqual(['UPDATE body', T(-20)])
  expect(said(set(board(listed(report('UPDATE', -20))), 'WORKING', -5, {}))).toEqual(['UPDATE body', T(-20)])
  expect(said(board(listed({ ...report('UPDATE', -20, ''), text: null, textAt: null })))).toEqual(['Nothing said yet', null])
})

test('what is missing is of the line, until a newer report; a parked one waits for what it parked on', () => {
  const missing = (b: Board) => only(b).missing
  const lined = (min: number, s = listed(report('UPDATE', -20))) => set(board(s), 'WORKING', min, { line: 'LINE', missing: 'the review' })
  expect(missing(lined(-20))).toBe('the review')
  expect(missing(lined(-21))).toBe(null)
  expect(missing(board(listed()))).toBe(null)
  const parked = (waitsOn: string[]) => listed({ status: 'parked', waitsOn })
  expect(missing(board(parked(['pr acme/shop#40', 'until 2026-02-01', 'a message'])))).toBe('pr acme/shop#40, until 2026-02-01')
  expect(missing(board(parked(['a message'])))).toBe(null)
  // Set before the park, or before what it said later, it may have come since.
  const parkedAt = (min: number) => ({ ...parked(['pr acme/shop#40']), updatedAt: T(min) }) as Listed
  expect([-6, -5, -4].map(min => missing(lined(-5, parkedAt(min))))).toEqual(['the review', 'the review', 'pr acme/shop#40'])
  const spoke = (min: number) => listed({ ...report('UPDATE', -120), textAt: T(min) })
  expect([-50, -49].map(min => missing(lined(-60, spoke(min))))).toEqual(['the review', null])
})

test('a finished one can be closed unless something known keeps it', () => {
  const done = (more: Record<string, unknown> = {}) => board(listed({ ...report('DONE', -20), ...more }))
  const got = (b: Board) => [only(b).group, only(b).open]
  expect(got(done())).toEqual(['finished', null])
  expect(got(done({ status: 'shell' }))).toEqual(['finished', 'a command of it still runs'])
  expect(got(done({ ownerAt: T(-20) }))).toEqual(['finished', null])
  expect(got(done({ ownerAt: T(-20) + 1 }))[0]).toBe('idle')
  expect(got(done({ status: 'busy' }))[0]).toBe('working')
  expect(got(done({ textAt: T(-10) }))).toEqual(['finished', null]) // the words of its turn
  expect(got(done({ textAt: T(-10) + 1 }))).toEqual(['finished', 'it went on after its DONE'])
  expect(got(set(done({ status: 'shell' }), 'IDLE', -5, { missing: 'kept for Friday' })))
    .toEqual(['finished', 'a command of it still runs; kept for Friday'])
  expect(got(board(listed(report('UPDATE', -20))))[0]).toBe('idle')
  expect(got(board(listed(report('POSTED', -20))))[0]).toBe('waiting')
  expect(got(set(done(), 'IDLE', -5))).toEqual(['finished', null])
  expect(got(set(done(), 'IDLE', -5, { missing: 'the owner keeps it for Friday' }))).toEqual(['finished', 'the owner keeps it for Friday'])
  expect(got(set(done(), 'WORKING', -5))[0]).toBe('working')
  expect(got(set(done(), 'WORKING', -21))[0]).toBe('finished') // DONE came after it
})

test('a list of sessions that is old, or could not be read again, closes nothing', () => {
  const done = board(listed(report('DONE', -20)))
  const open = (b: Board, at: number) => view(b, at).going[0]!.rows[0]!.open
  expect(open(done, T(2))).toBe(null)
  expect(open(done, T(2) + 1)).toBe('the session list is old')
  expect(open(applySweep(done, { error: 'down' }, T(1)), T(1))).toBe('the session list is old')
})

test('a parked one that finished and waits for nothing says so; one that waits does not', () => {
  const parked = (more: Record<string, unknown>) => only(board(listed({ status: 'parked', updatedAt: T(-15), waitsOn: ['a message'], ...more })))
  expect(parked(report('DONE', -20))).toMatchObject({ group: 'parked', isDone: true, open: null })
  expect(parked({ ...report('DONE', -20), waitsOn: ['until 2026-02-01', 'a message'] })).toMatchObject({ isDone: true, open: 'until 2026-02-01' })
  expect(parked(report('POSTED', -20)).isDone).toBe(false)
})

test('one that was said to be working and parked since is parked', () => {
  const at = (min: number) => only(set(board(listed({ status: 'parked', updatedAt: T(-5) })), 'WORKING', min)).group
  expect([-6, -5, -4].map(at)).toEqual(['parked', 'working', 'working'])
})

test('one that the day list names keeps its row, and is not to be closed', () => {
  const named = (s: Listed) => applyDay(board(s), { app: { at: new Date(NOW).toISOString(), classes: [{ id: 'q', rows: [{ text: 'x', session: 'a' }] }] } })
  expect(only(named(listed(report('DONE', -20))))).toMatchObject({ group: 'finished', open: 'the day list names it' })
  expect(only(named(listed({ asks: [{ group: 'maybe', text: 'Shall I delete it?', at: T(-19) }] }))).group).toBe('idle')
})

test('what the coordinator said after a DONE decides: idle or really parked, it is done; anything else, it is not', () => {
  const done = (more: Record<string, unknown> = {}) => board(listed({ ...report('DONE', -60), textAt: T(-59), ...more }))
  const parked = { status: 'parked', updatedAt: T(-5), waitsOn: ['a message'] }
  expect(only(set(done(), 'PARKED', -5)).isDone).toBe(false)
  expect(only(set(done(parked), 'PARKED', -4)).isDone).toBe(true)
  expect(only(set(done(parked), 'WORKING', -30, { line: 'new order', missing: 'the migration' })).isDone).toBe(false)
  expect(only(set(done(parked), 'WAITING_ON_OTHERS', -30)).isDone).toBe(false)
  // Its words after that line are of something new; those before it the coordinator saw.
  const spoke = (min: number) => only(set(done({ textAt: T(min) }), 'IDLE', -30)).open
  expect([-30, -29].map(spoke)).toEqual([null, 'it went on after its DONE'])
  expect(only(done({ ...parked, status: 'waking' })).open).toBe('it is waking up')
})

test('the marks of a text are left out', () => {
  expect(only(board(listed({ text: '**Done:** the `form` is up' }))).text).toBe('Done: the form is up')
  expect(only(board(listed({ text: 'see src/**/*.ts, 2**10' }))).text).toBe('see src/**/*.ts, 2**10')
  expect(only(board(listed({ text: '**x** and **y**' }))).text).toBe('x and y')
})

test('one that waits on the owner, or is blocked, has its row above and none here', () => {
  for (const event of ['NEEDS-OWNER', 'PAGE-READY']) {
    expect(view(board(listed({ questions: [{ event, label: event, body: 'Q', at: T(-5) }] })), NOW).going).toEqual([])
  }
  expect(view(board(listed({ asks: [{ group: 'blocked', text: 'BLOCKED: x', at: T(-5) }] })), NOW).going).toEqual([])
  expect(view(set(board(listed()), 'NEEDS_YOU', -5), NOW).going).toEqual([])
})

test('set_rows takes what is missing as text only', () => {
  expect(applyRows(EMPTY, [{ session: 'a', group: 'WORKING', missing: 3 }], NOW)).toEqual({ error: 'rows[0].missing must be a string' })
  expect('missing' in set(EMPTY, 'WORKING', 0, { line: 'L', missing: ' ' }).lines.a!).toBe(false)
})

const sessions = swept(
  session('acme web', { status: 'busy', ...report('UPDATE', -3, 'the form is drawn') }),
  session('acme api', { ...report('DONE', -30, 'merged'), textAt: T(-29) }),
  session('acme doc', { status: 'shell', ...report('DONE', -40, 'published'), textAt: T(-39) }),
  session('AC-12', { status: 'parked', waitsOn: ['pr acme/shop#40', 'a message'], updatedAt: T(-44), ...report('POSTED', -50, 'review up'), textAt: T(-45) }),
)
const who = (rows: boolean) => ({ kind: 'coordinator', name: 'coordinator', coordinator: '', events: EVENTS, todo: false, tags: '', rows })

test('with rows, each session has one that opens its window', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { who: who(true), sweep: sessions, day: ownDay() })
  await start($, clock)
  const { ui, text } = await screen($)
  const order = ['WORKING  1', 'acme web', 'the form is drawn', 'FINISHED  2', 'acme api', 'CAN BE CLOSED', 'merged', 'acme doc',
    'STILL OPEN: a command of it still runs', 'PARKED  1', 'AC-12', 'review up', 'Waits for: pr acme/shop#40']
  const places = order.map(o => text.indexOf(o))
  expect(order.filter(o => !text.includes(o))).toEqual([])
  expect([...places].sort((a, b) => a - b)).toEqual(places)
  expect(text).toContain('Nothing waits on you')
  expect(text).not.toContain('working 1 ·')
  await ui.press({ key: 'open:acme api' })
  await clock.settle()
  expect(w.runs.some(a => String(a[2]).endsWith('/window.py') && a[4] === 'acme api')).toBe(true)
  await ui.press({ key: 'open:AC-12' })
  await clock.settle()
  expect(w.toasts.join()).toContain('AC-12 is parked')
})

test('with rows, what the day list has waiting on others is still counted', async ($, on) => {
  const day = { app: { at: new Date(NOW).toISOString(), classes: [{ id: 'waiting', rows: [{ text: 'x' }, { text: 'y' }] }] } }
  const { clock } = world(on, 'coordinator', { who: who(true), sweep: sessions, day })
  await start($, clock)
  expect((await screen($)).text).toContain('waiting on others in the day list 2')
})

test('without rows, only the totals', async ($, on) => {
  const { clock } = world(on, 'coordinator', { who: who(false), sweep: sessions, day: ownDay() })
  await start($, clock)
  const { text } = await screen($)
  expect(text).not.toContain('acme web')
  expect(text).toContain('working 1 ·')
})
