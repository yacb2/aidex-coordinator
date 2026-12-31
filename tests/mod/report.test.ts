import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

import { EVENTS, start, world } from './world'

type Origin = 'composer' | 'bridge' | 'peer' | 'task-notification'
type Turn = {
  text?: string; origin?: Origin; command?: boolean; aborted?: boolean; agentId?: string; answer?: string; during?: () => Promise<unknown>
}

async function turn($: Engine, clock: { settle: () => Promise<void> }, t: Turn = {}, id = 't1') {
  const text = t.text ?? 'do it'
  await $.prompt.submit({
    text, origin: { kind: t.origin ?? 'composer' }, wait: false,
    ...(t.command ? { command: { name: 'x', args: '' } as never } : {}),
  })
  await $.turn.start({ text, turnId: id, ...(t.agentId ? { agentId: t.agentId } : {}) })
  await t.during?.()
  await $.turn.complete({
    answer: t.answer ?? 'Pushed   the\nfix.', durationMs: 1, isAborted: t.aborted === true, turnId: id,
    reason: t.aborted ? 'aborted' : 'answer', ...(t.agentId ? { agentId: t.agentId } : {}),
  })
  await clock.settle()
}

const send = ($: Engine, to: string, text: string, agentId?: string) =>
  $.session.send({ to, text, origin: { kind: 'model' }, ...(agentId ? { agentId } : {}) })

test("a worker's owner turn with no report is reported, once", async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock)
  await $.turn.complete({ answer: 'again', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
  await clock.settle()

  expect(w.sends).toEqual([{ to: 'coordinator (2)', text: '[shop#40] OWNER-TURN: Pushed the fix.' }])
})

test('two turns that ended with the same words are told in two messages that differ', async ($, on) => {
  // Claude Code drops a message that repeats the one before, and its notice of that starts a turn in the worker, also after a No.
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  for (const id of ['t1', 't2', 't3']) {
    await turn($, clock, { answer: '' }, id)
    await clock.advance(1000)
  }
  expect(w.sends).toHaveLength(3)
  expect(new Set(w.sends.map(s => s.text)).size).toBe(3)
  for (const s of w.sends) expect(s.text).toStartWith('[shop#40] OWNER-TURN: (no text)')
})

test("the project's own word for the event is used, and a long answer is cut", async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), events: { ...EVENTS, 'ROBIN-TURN': 'OWNER-TURN' } }
  await start($, clock)
  await turn($, clock, { origin: 'bridge', answer: 'x'.repeat(500) })

  expect(w.sends[0]!.text).toStartWith('[shop#40] ROBIN-TURN: xxx')
  expect(w.sends[0]!.text.length).toBe('[shop#40] ROBIN-TURN: '.length + 200)
})

for (const [sort, t] of [
  ['a wake by the watcher', { text: '[park-watcher] WAKE: a review' }],
  ['a command', { command: true }],
  ['an aborted turn', { aborted: true }],
  ["a subagent's turn", { agentId: 'a1' }],
  ['a turn another session started', { origin: 'peer' }],
  ['a notification', { origin: 'task-notification' }],
] as [string, Turn][]) {
  test(`${sort} is not reported`, async ($, on) => {
    const { w, clock } = world(on, 'worker')
    await start($, clock)
    await turn($, clock, t)

    expect(w.sends).toEqual([])
  })
}

const OPENING = 'shop#40\n1. **Goal:** review it'

test('the prompt that a worker was opened with is not a turn of the owner', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { text: OPENING })
  expect(w.sends).toEqual([])

  await turn($, clock, { answer: 'Changed.' }, 't2')
  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] OWNER-TURN: Changed.'])
})

test('what the owner writes while the opening prompt runs is reported', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const during = () => $.prompt.submit({ text: 'wait', origin: { kind: 'composer' }, wait: false, turnId: 't1' })
  await turn($, clock, { text: OPENING, during })

  expect(w.sends).toHaveLength(1)
})

for (const [sort, first, second] of [
  ['with another first line', 'shop#401\n1. go', undefined],
  ['with the name inside a line', 'shop#40 go on', undefined],
  ['later than the first turn', 'do it', OPENING],
] as [string, string, string | undefined][]) {
  test(`a prompt ${sort} is the owner's`, async ($, on) => {
    const { w, clock } = world(on, 'worker')
    await start($, clock)
    await turn($, clock, { text: first })
    if (second !== undefined) await turn($, clock, { text: second }, 't2')

    expect(w.sends).toHaveLength(second === undefined ? 1 : 2)
  })
}

test('a prompt that was dropped does not make the next turn the owner\'s', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await $.prompt.submit({ text: 'dropped', origin: { kind: 'composer' }, wait: false })
  await $.turn.start({ text: '', turnId: 't2' })
  await $.turn.complete({ answer: 'x', durationMs: 1, isAborted: false, turnId: 't2', reason: 'answer' })
  await clock.settle()

  expect(w.sends).toEqual([])
})

test('a prompt of the owner into a running turn makes it his', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const during = () => $.prompt.submit({ text: 'and this', origin: { kind: 'composer' }, wait: false, turnId: 't1' })
  await turn($, clock, { origin: 'peer', during })

  expect(w.sends).toHaveLength(1)
})

test('a report sent in the turn is enough; another message is not', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: () => send($, 'coordinator (2)', '[shop#40] POSTED: up') })
  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] POSTED: up'])
  await turn($, clock, { during: () => send($, 'robin', '[shop#40] FOUND: for you') }, 't2')
  await turn($, clock, { during: () => send($, 'coordinator (2)', 'a question, not a report') }, 't3')
  await turn($, clock, { during: () => send($, 'coordinator (2)', '[shop#40] POSTED: from a subagent', 'a1') }, 't4')

  expect(w.sends.filter(s => s.text.includes('OWNER-TURN'))).toHaveLength(3)
})

test('a report whose event is written with a space counts', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: () => send($, 'coordinator (2)', '[shop#40] NEEDS OWNER: a go') })

  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] NEEDS OWNER: a go'])
  expect(w.runs.find(a => a[3] === 'address')!.at(-1)).toBe('NEEDS-OWNER')
})

test('a report that was not delivered does not count', async ($, on) => {
  const { w, clock } = world(on, 'worker', { delivered: false })
  await start($, clock)
  await turn($, clock, { during: () => send($, 'coordinator (2)', '[shop#40] POSTED: up') })

  expect(w.sends.map(s => s.text)).toContain('[shop#40] OWNER-TURN: Pushed the fix.')
  expect(w.logs.join()).toContain('not delivered: gone')
})

test('a report to a coordinator that handed off goes to the current one', async ($, on) => {
  const { w, clock } = world(on, 'worker', { address: () => ({ to: 'coordinator (2)', coordinator: true }) })
  await start($, clock)
  await turn($, clock, { during: () => send($, 'coordinator', '[shop#40] NEEDS-ROBIN: a go') })

  expect(w.sends).toEqual([{ to: 'coordinator (2)', text: '[shop#40] NEEDS-ROBIN: a go' }])
  const asked = w.runs.find(a => a[3] === 'address')!
  expect(asked.slice(3)).toEqual(['address', 'coordinator', 'NEEDS-OWNER'])
})

for (const kind of ['coordinator', 'named', 'none']) {
  test(`a ${kind} session reports nothing and readdresses nothing`, async ($, on) => {
    const { w, clock } = world(on, kind)
    await start($, clock)
    await turn($, clock, { text: 'Continue from the handoff brief.', during: () => send($, 'coordinator', '[shop#40] DONE: x') })

    expect(w.sends.map(s => s.text)).toEqual(['[shop#40] DONE: x'])
    expect(w.runs.filter(a => a[3] === 'address')).toHaveLength(0)
  })
}

test('a successor says RESUMED once', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const text = 'Continue from the handoff brief.'
  await turn($, clock, { text })
  await turn($, clock, { text, origin: 'peer' }, 't2')

  expect(w.sends).toEqual([{ to: 'coordinator (2)', text: '[shop#40] RESUMED: successor started from the handoff brief' }])
})

test('a brief that is not the first turn is not a successor', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { origin: 'peer' })
  await turn($, clock, { text: 'Continue from the handoff brief.', origin: 'peer' }, 't2')

  expect(w.sends).toEqual([])
})

test('with no coordinator to tell there is one log line and no error', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), coordinator: '' }
  await start($, clock)
  await turn($, clock)

  expect(w.sends).toEqual([])
  expect(w.logs).toHaveLength(1)
  expect(w.logs[0]).toContain('no coordinator')
})

test('the coordinator is looked for again at each report', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock)
  w.who = { ...(w.who as object), coordinator: 'coordinator (3)' }
  await turn($, clock, {}, 't2')

  expect(w.sends.map(s => s.to)).toEqual(['coordinator (2)', 'coordinator (3)'])
})

test('the end of the turn waits on nothing', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  w.whoWaits = 60_000
  await turn($, clock)
  expect(w.sends).toEqual([])
  await clock.advance(60_000)

  expect(w.sends).toHaveLength(1)
})

test('a prompt queued into one turn makes the turn it starts his', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const during = () => $.prompt.submit({ text: 'later', origin: { kind: 'composer' }, wait: true, turnId: 't1' })
  await turn($, clock, { origin: 'peer', during })
  for (const id of ['t2', 't3']) {
    await $.turn.start({ text: 'later', turnId: id })
    await $.turn.complete({ answer: id, durationMs: 1, isAborted: false, turnId: id, reason: 'answer' })
    await clock.settle()
  }

  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] OWNER-TURN: Pushed the fix.', '[shop#40] OWNER-TURN: t2'])
})

test("a subagent's turn inside the owner's changes nothing of it", async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: () => $.turn.start({ text: 'sub', turnId: 's', agentId: 'a1' }) })

  expect(w.sends).toHaveLength(1)
})

test("a subagent's end inside the owner's turn does not spend it", async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const end = { answer: 'from the subagent', durationMs: 1, isAborted: false, turnId: 's', reason: 'answer' as const, agentId: 'a1' }
  await turn($, clock, { during: () => $.turn.complete(end) })

  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] OWNER-TURN: Pushed the fix.'])
})

test('a report another plugin sends is not the session telling', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  const during = () => $.session.send({ to: 'coordinator (2)', text: '[shop#40] DONE: x', origin: { kind: 'plugin', name: 'other' } })
  await turn($, clock, { during })

  expect(w.sends.filter(s => s.text.includes('OWNER-TURN'))).toHaveLength(1)
})

const KICKOFF = 'Continue from the handoff brief.'

test('RESUMED waits for the end of the first turn', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  let during = -1
  await turn($, clock, { text: KICKOFF, during: async () => {
    await clock.settle()
    during = w.sends.length
  } })

  expect([during, w.sends.length]).toEqual([0, 1])
})

test('RESUMED that the model sent is not sent again', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { text: KICKOFF, during: () => send($, 'coordinator (2)', '[shop#40] RESUMED: from robin') })

  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] RESUMED: from robin'])
})

test('another report in the first turn does not stand for RESUMED', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { text: KICKOFF, during: () => send($, 'coordinator (2)', '[shop#40] UPDATE: reading') })

  expect(w.sends.map(s => s.text)).toEqual(['[shop#40] UPDATE: reading', '[shop#40] RESUMED: successor started from the handoff brief'])
})

test('a prompt of the owner after a report makes the turn owe one again', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: async () => {
    await send($, 'coordinator (2)', '[shop#40] POSTED: up')
    await $.prompt.submit({ text: 'and now this', origin: { kind: 'composer' }, wait: false, turnId: 't1' })
  } })
  const owed = () => w.sends.filter(s => s.text.includes('OWNER-TURN'))
  // No turn starts with that text: it went into the one that had reported.
  await clock.advance(5000)

  expect(owed().map(s => s.text)).toEqual(['[shop#40] OWNER-TURN: Pushed the fix.'])
})

test('a prompt that starts the next turn takes its debt with it', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: async () => {
    await send($, 'coordinator (2)', '[shop#40] POSTED: up')
    await $.prompt.submit({ text: 'and now this', origin: { kind: 'composer' }, wait: true, turnId: 't1' })
  } })
  await $.turn.start({ text: 'and now this', turnId: 't2' })
  await send($, 'coordinator (2)', '[shop#40] POSTED: again')
  await $.turn.complete({ answer: 'ok', durationMs: 1, isAborted: false, turnId: 't2', reason: 'answer' })
  await clock.advance(5000)

  expect(w.sends.filter(s => s.text.includes('OWNER-TURN'))).toEqual([])
})

test('a report sent after the prompt pays the debt', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: async () => {
    await send($, 'coordinator (2)', '[shop#40] POSTED: up')
    await $.prompt.submit({ text: 'and now this', origin: { kind: 'composer' }, wait: false, turnId: 't1' })
    await send($, 'coordinator (2)', '[shop#40] UPDATE: done that too')
  } })
  await clock.advance(5000)

  expect(w.sends.filter(s => s.text.includes('OWNER-TURN'))).toEqual([])
})

test('who failing once at the end of a turn is asked again', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  w.whoFailures = 1
  await turn($, clock)

  expect(w.sends).toHaveLength(1)
  expect(w.logs).toEqual([])
})

test('who failing twice leaves one log line', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  w.who = 'fails'
  await turn($, clock)

  expect(w.sends).toEqual([])
  expect(w.logs).toHaveLength(1)
  expect(w.logs[0]).toContain('OWNER-TURN not sent: boom')
})

test('a coordinator whose name is shared is addressed by its session id', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), coordinatorId: 'abc-123' }
  await start($, clock)
  await turn($, clock)

  expect(w.sends).toHaveLength(1)
  expect(w.sends[0]!.to).toContain('abc-123')
})

test('a worker that is suddenly nobody is asked again, and logged once', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { origin: 'peer' })
  w.who = { kind: 'none', reason: 'this session has no name' }
  await turn($, clock, {}, 't2')

  expect(w.sends).toEqual([])
  expect(w.logs).toHaveLength(1)
  expect(w.logs[0]).toContain('this session has no name')
  expect(w.runs.filter(a => a[3] === 'who')).toHaveLength(3)
})

test('a prompt that starts the next turn is reported by that turn alone', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)
  await turn($, clock, { during: async () => {
    await send($, 'coordinator (2)', '[shop#40] POSTED: up')
    await $.prompt.submit({ text: 'and now this', origin: { kind: 'composer' }, wait: true, turnId: 't1' })
  } })
  await $.turn.start({ text: 'and now this', turnId: 't2' })
  await clock.advance(5000)
  await $.turn.complete({ answer: 'did it', durationMs: 1, isAborted: false, turnId: 't2', reason: 'answer' })
  await clock.advance(5000)

  expect(w.sends.filter(s => s.text.includes('OWNER-TURN')).map(s => s.text)).toEqual(['[shop#40] OWNER-TURN: did it'])
})

const FILE = `/config/prompts/${'a1'.repeat(16)}.md`
const pointer = (file = FILE, name = 'shop#40') => `${name}\nYour first prompt is in this file: ${file}\nThe plugin puts its text here by itself.`

test('the first prompt of a worker comes from its file, which goes when that turn ends', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), prompts: '/config/prompts' }
  w.files = { [FILE]: OPENING }
  await start($, clock)
  const sent = (text: string, kind: Origin = 'composer') => $.prompt.submit({ text, origin: { kind }, wait: false }).then(r => r.text)

  // Dropped by somebody else: it is still there after the turn of another prompt, and for the next try.
  w.dropsOwner = true
  await sent(pointer())
  w.dropsOwner = false
  await $.turn.complete({ answer: 'Other.', durationMs: 1, isAborted: false, turnId: 't0', reason: 'answer' })
  await clock.settle()
  expect(w.files).toEqual({ [FILE]: OPENING })

  expect(await sent(pointer())).toBe(OPENING)
  expect(w.files).toEqual({ [FILE]: OPENING })
  await $.turn.start({ text: OPENING, turnId: 't1' })
  await $.turn.complete({ answer: 'Read.', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
  await clock.settle()
  expect(w.files).toEqual({})
  expect(w.sends).toEqual([])

  w.files = { [FILE]: OPENING }
  expect(await sent(pointer())).toBe(pointer())
})

for (const [sort, text, origin] of [
  ['of another folder', pointer(FILE.replace('config', 'home')), 'composer'],
  ['with a way out of the folder', pointer('/config/prompts/../secret.md'), 'composer'],
  ['with the prompt of another worker', pointer(FILE, 'shop#41'), 'composer'],
  ['that another session sent', pointer(), 'peer'],
  ['quoted in a text', `see this:\n${pointer()}`, 'composer'],
] as [string, string, Origin][]) {
  test(`a pointer ${sort} is a text like any other`, async ($, on) => {
    const { w, clock } = world(on, 'worker')
    w.who = { ...(w.who as object), prompts: '/config/prompts' }
    const files = { [FILE]: OPENING, [FILE.replace('config', 'home')]: OPENING, '/config/prompts/../secret.md': OPENING }
    w.files = { ...files }
    await start($, clock)

    expect((await $.prompt.submit({ text, origin: { kind: origin }, wait: false })).text).toBe(text)
    expect(w.files).toEqual(files)
  })
}
