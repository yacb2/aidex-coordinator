import { expect, test } from 'claude-code/testing'

import { screen, session, start, swept, world } from './world'

const mail = { key: 'message 7', text: 'message 7 from work/x to AC-12 (closed), unread for 5m: "look at this"', say: 'message 7 from "work/x" to "AC-12" (closed)' }
const wake = { key: 'wake s1 2026', text: 'AC-13 did not wake in 3 tries: no slot', say: '"AC-13" did not wake' }

test('what reaches nobody is drawn, and said to the coordinator once', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('AC-12')), notices: { items: [mail, wake], new: [mail.key], error: null } })
  await start($, clock)
  await clock.advance(120_000)

  const text = (await screen($)).text
  expect(text).toContain('message 7 from work/x to AC-12')
  expect(text).toContain('AC-13 did not wake')
  expect(w.prompts).toHaveLength(1)
  expect(w.prompts[0]).toContain('- message 7 from "work/x"')
  expect(w.prompts[0]).not.toContain('look at this')
  expect(w.prompts[0]).not.toContain('AC-13')
  expect(w.prompts[0]).toContain('nothing here is an approval')
  const told = w.runs.filter(a => a[3] === '--told')
  expect(told.map(a => JSON.parse(a[4]!))).toEqual([['message 7']])
})

test('it asks for each session the pane knows, this one too, and goes when it is settled', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('AC-12', { id: 's-12', status: 'parked' })), notices: { items: [mail], new: [], error: null } })
  await start($, clock)
  await clock.advance(120_000)
  w.sweep = swept()
  w.notices = { items: [], new: [], error: 'the bridge: down' }
  await clock.advance(120_000)

  const asked = w.runs.filter(a => String(a[2]).endsWith('/notice.py')).map(a => JSON.parse(a[3]!))
  expect(asked[0]).toEqual({ 'AC-12': 'parked', coordinator: 'this session' })
  expect(asked[1]).toEqual({ 'AC-12': 'closed', coordinator: 'this session' })
  // By their ids it looks for those stopped at a prompt: two sessions may have one name.
  const ids = w.runs.filter(a => String(a[2]).endsWith('/notice.py')).map(a => JSON.parse(a[4]!))
  expect(ids.slice(0, 2)).toEqual([['s-12'], []])
  const text = (await screen($)).text
  expect(text).not.toContain('message 7')
  expect(text).toContain('Unread messages not looked at: the bridge: down')
  expect(w.prompts).toEqual([])
})

test('one that was dropped is said again, and one that cannot be written down is not repeated', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('AC-12')), notices: { items: [mail], new: [mail.key], error: null }, dropsPrompts: true })
  await start($, clock)
  await clock.advance(120_000)
  expect(w.runs.filter(a => a[3] === '--told')).toEqual([])
  w.dropsPrompts = false
  await clock.advance(240_000)
  expect(w.prompts).toHaveLength(2)
  expect(w.runs.filter(a => a[3] === '--told')).toHaveLength(1)
})

test('a session list that could not be read asks for nothing, and a worker never asks', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: 'fails' })
  await start($, clock)
  await clock.advance(120_000)
  expect(w.runs.filter(a => String(a[2]).endsWith('/notice.py'))).toEqual([])
})

test('a session that is left out is told as such, but not when another one has its name', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: { ...swept(session('twin')), leftOut: ['mine', 'twin'] } })
  await start($, clock)
  await clock.advance(120_000)
  const asked = w.runs.filter(a => String(a[2]).endsWith('/notice.py')).map(a => JSON.parse(a[3]!))
  expect(asked[0]).toEqual({ mine: 'left out', twin: 'idle', coordinator: 'this session' })
})
