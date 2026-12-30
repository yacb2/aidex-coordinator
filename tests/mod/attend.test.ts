// Which sessions get a window: scripts/attend.py is told what asks for the owner, and decides whether it asked before.
import { expect, test } from 'claude-code/testing'

import { EMPTY, applyDay, applyReport, applyRows, applySweep, asksOf, freeOf } from '../../hooks/pane/board'
import type { Board, Listed } from '../../types'
import { EVENTS, NOW, session, start, swept, world } from './world'

const listed = (name: string, more: Record<string, unknown> = {}) => session(name, more) as unknown as Listed
const board = (sessions: Listed[], detached = sessions.map(s => s.name), from: Board = EMPTY) =>
  applySweep(from, { sessions, detached, unreadable: [] }, NOW)
const asked = (event: string, at = 5) => ({ questions: [{ event, label: event, body: 'Q', at }] })
const line = (from: Board, group: string, name = 'a', at = NOW) => (applyRows(from, [{ session: name, group, line: 'L' }], at) as { board: Board }).board

test('what asks for the owner, and what does not', () => {
  const one = (more: Record<string, unknown>) => asksOf(board([listed('a', more)])).map(({ question, dialog, where }) => [question, dialog, where])
  expect(one(asked('NEEDS-OWNER'))).toEqual([[5, 0, 'none']])
  expect(one(asked('PAGE-READY'))).toEqual([[5, 0, 'none']])
  expect(one({ status: 'waiting', updatedAt: 8 })).toEqual([[0, 8, 'none']])
  expect(one({ status: 'waiting', updatedAt: 8, ...asked('NEEDS-OWNER') })).toEqual([[5, 8, 'none']])
  expect(one({ status: 'parked', ...asked('NEEDS-OWNER') })).toEqual([[5, 0, 'parked']])
  expect(one({ status: 'waking', ...asked('NEEDS-OWNER') })).toEqual([[5, 0, 'parked']])
  for (const more of [
    {}, { status: 'busy' }, { status: 'parked' },
    { asks: [{ group: 'blocked', text: 'BLOCKED: x', at: 5 }] }, { asks: [{ group: 'maybe', text: 'shall I?', at: 5 }] },
    { ...asked('NEEDS-OWNER'), ownerAt: 6 }, { ...asked('NEEDS-OWNER'), report: { event: 'DONE', body: '', at: 6 } },
  ]) expect(one(more)).toEqual([])
})

test('the newest question counts, and one with a window is told as such', () => {
  const heard = applyReport(board([listed('a', asked('PAGE-READY'))], []), '[a] NEEDS-OWNER: a go', EVENTS, 9)
  expect(asksOf(heard)).toEqual([{ id: 'a', name: 'a', question: 9, dialog: 0, where: 'window' }])
})

test('a line of the coordinator asks nothing by itself, and over a question changes nothing of it', () => {
  expect(asksOf(line(board([listed('a')]), 'NEEDS_YOU'))).toEqual([])
  const open = board([listed('a', asked('NEEDS-OWNER'))])
  expect(asksOf(line(open, 'NEEDS_YOU'))).toEqual(asksOf(open))
  expect(asksOf(line(open, 'WORKING'))).toEqual([])
})

test('two sessions with one name, and one that is not listed, get none', () => {
  const twin = (id: string) => ({ ...listed('a', asked('NEEDS-OWNER')), id })
  expect(asksOf(board([twin('x'), twin('y')]))).toEqual([])
  expect(asksOf(applyReport(board([listed('b')]), '[a] NEEDS-OWNER: a go', EVENTS, 9))).toEqual([])
})

const calls = (runs: string[][]) => runs.filter(a => String(a[2]).endsWith('/scripts/attend.py')).map(a => JSON.parse(a[3]!))

test('each look at the sessions tells what asks, and nothing when nothing does', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: { ...swept(session('AC-12', asked('NEEDS-OWNER', NOW - 5))), detached: ['AC-12'] } })
  await start($, clock)
  expect(calls(w.runs)).toEqual([[{ id: 'AC-12', name: 'AC-12', question: NOW - 5, dialog: 0, where: 'none' }]])

  w.sweep = swept(session('AC-12'))
  await clock.advance(30_000)
  expect(calls(w.runs)).toHaveLength(2) // the question is still held: nothing settled it
  w.sweep = swept(session('AC-12', { ownerAt: NOW }))
  await clock.advance(90_000)
  expect(calls(w.runs)).toHaveLength(2)
})

test('a list that could not be read opens nothing', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: 'fails' })
  await start($, clock)
  expect(calls(w.runs)).toEqual([])
})

test('a window that did not come is said', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', {
    sweep: swept(session('AC-12', asked('NEEDS-OWNER'))), attendFails: { 'AC-12': 'no such session' },
  })
  await start($, clock)
  expect(w.logs.join()).toContain('window of AC-12: no such session')
})

test('a last text that ends in a question asks too, until he writes there or a later line settles it', () => {
  const maybe = { asks: [{ group: 'maybe', text: 'shall I?', at: 5 }], textAt: 5 }
  const one = (from: Board) => asksOf(from).map(a => a.question)
  expect(one(board([listed('a', maybe)]))).toEqual([5])
  expect(one(board([listed('a', { ...maybe, ownerAt: 6 })]))).toEqual([])
  expect(one(board([listed('a', { ...maybe, textAt: 7 })]))).toEqual([]) // a report that he may have answered
  expect(one(board([listed('a', { ...maybe, status: 'parked' })]))).toEqual([])
  expect(one(line(board([listed('a', maybe)]), 'WAITING_ON_OTHERS'))).toEqual([])
  const late = { asks: [{ group: 'maybe', text: 'anything else?', at: NOW }], textAt: NOW }
  const reported = (at: number) => one(board([listed('a', { ...late, report: { event: 'DONE', body: '', at } })]))
  expect(reported(NOW - 5)).toEqual([])
  expect(reported(NOW - 601_000)).toEqual([NOW])
})

test('whose window may go: it reported after his last word, holds nothing of his, and is quiet', () => {
  const quiet = { updatedAt: NOW - 601_000, report: { event: 'POSTED', body: '', at: 9 } }
  const free = (more: object, group?: string) => {
    const b = board([listed('a', { ...quiet, ...more })], [])
    return freeOf(group === undefined ? b : line(b, group), NOW).map(s => s.name)
  }
  expect(free({})).toEqual(['a'])
  expect(free({ ownerAt: 8 })).toEqual(['a'])
  expect(free({}, 'WAITING_ON_OTHERS')).toEqual(['a'])
  for (const more of [
    { ownerAt: 9 }, { status: 'busy' }, { status: 'shell' }, { status: 'waiting' }, { status: 'parked' }, { updatedAt: NOW - 599_000 }, { report: null },
    { report: { event: 'PAGE-READY', body: '', at: 9 } }, { report: { event: 'BLOCKED', body: '', at: 9 } }, asked('NEEDS-OWNER', 10),
    { asks: [{ group: 'maybe', text: 'ok?', at: 10 }], textAt: 10 },
  ]) expect(free(more)).toEqual([])
  expect(free({}, 'NEEDS_YOU')).toEqual([])
  const inDay = applyDay(board([listed('a', quiet)], []), { app: { classes: [{ id: 'x', rows: [{ text: 'decide', session: 'a' }] }] } })
  expect(inDay.day!.items).toHaveLength(1)
  expect(freeOf(inDay, NOW)).toEqual([])
  expect(freeOf(board([listed('a', quiet)]), NOW)).toEqual([])
})
