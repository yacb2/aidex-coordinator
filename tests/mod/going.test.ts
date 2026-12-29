// How each session goes, for a profile that asks for a row for each: the last thing said, what is missing, whether it can be closed.
import { expect, test } from 'claude-code/testing'

import { EMPTY, applyRows, applySweep, view } from '../../hooks/pane/board'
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
  expect(missing(lined(-5, parked(['pr acme/shop#40'])))).toBe('the review')
})

test('a finished one can be closed unless something known keeps it', () => {
  const done = (more: Record<string, unknown> = {}) => board(listed({ ...report('DONE', -20), ...more }))
  const got = (b: Board) => [only(b).group, only(b).open]
  expect(got(done())).toEqual(['finished', null])
  expect(got(done({ status: 'shell' }))).toEqual(['finished', 'a command of it still runs'])
  expect(got(done({ ownerAt: T(-20) }))).toEqual(['finished', null])
  expect(got(done({ ownerAt: T(-20) + 1 }))[0]).toBe('idle')
  expect(got(done({ status: 'busy' }))[0]).toBe('working')
  expect(got(done({ status: 'parked' }))[0]).toBe('parked')
  expect(got(board(listed(report('UPDATE', -20))))[0]).toBe('idle')
  expect(got(board(listed(report('POSTED', -20))))[0]).toBe('waiting')
  expect(got(set(done(), 'IDLE', -5))).toEqual(['finished', null])
  expect(got(set(done(), 'IDLE', -5, { missing: 'the owner keeps it for Friday' }))).toEqual(['finished', 'the owner keeps it for Friday'])
  expect(got(set(done(), 'WORKING', -5))[0]).toBe('working')
  expect(got(set(done(), 'WORKING', -21))[0]).toBe('finished') // DONE came after it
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
  session('acme api', { ...report('DONE', -30, 'merged') }),
  session('acme doc', { status: 'shell', ...report('DONE', -40, 'published') }),
  session('AC-12', { status: 'parked', waitsOn: ['pr acme/shop#40', 'a message'], ...report('POSTED', -50, 'review up'), textAt: T(-45) }),
)
const who = (rows: boolean) => ({ kind: 'coordinator', name: 'coordinator', coordinator: '', events: EVENTS, todo: false, tags: '', rows })

test('with rows, each session has one that opens its window', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { who: who(true), sweep: sessions, day: ownDay() })
  await start($, clock)
  const { ui, text } = await screen($)
  const order = ['WORKING  1', 'acme web', 'the form is drawn', 'FINISHED  2', 'acme api', 'CAN BE CLOSED', 'merged', 'acme doc',
    'STILL OPEN: a command of it still runs', 'PARKED  1', 'AC-12', 'review up', 'Waits for: pr acme/shop#40', 'working 1 ·']
  const places = order.map(o => text.indexOf(o))
  expect(order.filter(o => !text.includes(o))).toEqual([])
  expect([...places].sort((a, b) => a - b)).toEqual(places)
  expect(text).toContain('Nothing waits on you')
  await ui.press({ key: 'open:acme api' })
  await clock.settle()
  expect(w.runs.some(a => String(a[2]).endsWith('/window.py') && a[4] === 'acme api')).toBe(true)
  await ui.press({ key: 'open:AC-12' })
  await clock.settle()
  expect(w.toasts.join()).toContain('AC-12 is parked')
})

test('without rows, only the totals', async ($, on) => {
  const { clock } = world(on, 'coordinator', { who: who(false), sweep: sessions, day: ownDay() })
  await start($, clock)
  const { text } = await screen($)
  expect(text).not.toContain('acme web')
  expect(text).toContain('working 1 ·')
})
