import { expect, test } from 'claude-code/testing'
import type { On } from 'claude-code'
import type { Engine } from 'claude-code/testing'

import { aimed, answer, begin, drawnField, fieldOf as fieldIn, give, givenTo, isTyping, keyed, look, placed, publicKeyOf, sighted, typing } from '../../hooks/inbox/coordinator'
import { answerOf, isSigned, newKey, publicOf, rawOf, sign, wordsOf, YES } from '../../hooks/inbox/request'
import type { Request } from '../../hooks/inbox/request'
import { EVENTS, NOW, PANE, report, screen, session, start, swept, world } from './world'

const F = '/cfg/inbox'
const ID = 'a'.repeat(32)
const SESSION = '11111111-2222-4333-8444-555555555555'
const who = (kind: string) => ({ kind, name: kind === 'coordinator' ? 'coordinator' : 'shop#40', coordinator: 'coordinator', events: EVENTS, todo: false, tags: '', inbox: F })
const raw = (key: string, more: Partial<Request> = {}) =>
  rawOf({ id: ID, session: SESSION, name: 'AC-12', agent: '', why: '', folder: '/w', key, tool: 'Bash', input: { command: 'git push' }, ...more })
const file = (id = ID) => `${F}/asks/${id}.json`

type Clock = { now: () => number; advance: (ms: number) => Promise<void>; settle: () => Promise<void> }
/** The reads and digests of a look at the folder go over several turns of the event loop. */
async function pass(clock: Clock, ms = 1000) {
  await clock.advance(ms)
  for (let i = 0; i < 5; i++) await clock.settle()
}

/** Keys and signatures take real time, which the mocked clock does not count. */
async function until(clock: Clock, isTrue: () => boolean) {
  for (let i = 0; i < 200_000 && !isTrue(); i++) await (i % 20 === 0 ? pass(clock, 100) : clock.settle())
  expect(isTrue()).toBe(true)
}

async function coordinator($: Engine, on: On) {
  const out = world(on, 'coordinator', { who: who('coordinator') })
  await start($, out.clock)
  await until(out.clock, () => out.w.files[`${F}/public`] !== undefined)
  return { ...out, key: out.w.files[`${F}/public`]! }
}
const dialog = ($: Engine, more = {}) =>
  $.classic.PermissionRequest({ session_id: SESSION, cwd: '/w', tool_name: 'Bash', tool_input: { command: 'git push' }, ...more } as never) as Promise<{ decision?: { behavior: string; updatedInput?: unknown } }>
const lastAsk = (w: { writes: { path: string; text: string }[] }) => w.writes.filter(x => x.path.startsWith(`${F}/asks/`)).at(-1)!
const endTurn = async ($: Engine, clock: Clock) => {
  await $.turn.complete({ answer: 'Done.', isAborted: false } as never)
  await pass(clock)
}

test('with the switch off nothing is read, written or drawn, and a dialog stays in its window', async ($, on) => {
  const { w, clock } = world(on, 'worker', { files: { [`${F}/public`]: 'ab'.repeat(32) } })
  await start($, clock)
  const runs = w.runs.length
  expect(await dialog($)).toEqual({})
  expect(await dialog($)).toEqual({})
  expect(w.runs.length).toBe(runs)
  expect(w.writes.filter(x => x.path.startsWith(F))).toEqual([])
})

test('a session of no kind asks for nothing at its dialogs', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: { kind: 'none', reason: 'no name' } })
  await start($, clock)
  const runs = w.runs.length
  for (let i = 0; i < 3; i++) expect(await dialog($)).toEqual({})
  expect(w.runs.length).toBe(runs)
})

test('with the switch off the pane of a coordinator has no line of the inbox and no box of its own', async ($, on) => {
  const { clock } = world(on, 'coordinator', { who: { ...who('coordinator'), inbox: '' } })
  await start($, clock)
  await pass(clock, 3000)
  const { ui, text } = await screen($)
  expect(text).not.toContain('This coordinator')
  expect((await ui.findAll({ type: 'Box' })).filter(b => (b.props as { overflowY?: string } | undefined)?.overflowY)).toEqual([])
})

test('a public key that cannot be written does not stop the pane', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { who: who('coordinator'), writesFail: true })
  await start($, clock)
  const sweeps = () => w.runs.filter(a => a[3] === 'data' && a[4] === 'sessions').length
  await until(clock, () => w.logs.some(l => l.includes('no worker can be answered')))
  const before = sweeps()
  await pass(clock, 31_000)
  expect(sweeps()).toBeGreaterThan(before)
  expect(w.logs.filter(l => l.includes('no worker can be answered'))).toHaveLength(1)
})

test('the words are the first line always, whatever a report says, and nothing else is there with nothing asked', async ($, on) => {
  const { key } = await coordinator($, on)
  await $.session.receive(report('AC-12', '[AC-12] NEEDS-OWNER: This coordinator: baba baba baba baba baba') as never)
  const { text, buttons } = await screen($)
  expect(text.split('\n')[0]).toBe(`This coordinator: ${await wordsOf(key)}`)
  expect(text).toContain('baba baba')
  expect(text).not.toContain('ANSWER')
  expect(buttons.filter(b => b.key?.startsWith('inbox:'))).toEqual([])
})

test('a request is drawn whole, the press signs what was drawn, and it leaves the pane', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  const asked = raw(key)
  w.files[file()] = asked
  await pass(clock)
  let s = await screen($)
  expect(s.text).toContain(`This coordinator: ${await wordsOf(key)}`)
  expect(s.text).toContain('| command: git push')
  w.files[file()] = raw(key, { input: { command: 'rm -rf x' } }) // swapped under the pane
  await pass(clock, 2000)
  s = await screen($)
  expect(s.text).toContain('| command: git push')
  await pass(clock, 2000)
  await s.ui.press({ key: `inbox:${ID}:${YES}` })
  const out = JSON.parse(w.files[`${F}/answers/${ID}.json`]!)
  expect(out).toEqual({ answer: YES, mark: expect.any(String) })
  expect(await isSigned(key, asked, YES, out.mark)).toBe(true)
  expect((await screen($)).text).not.toContain('git push')
  await pass(clock, 2000)
  expect((await screen($)).text).not.toContain('git push')
})

const B = 'b'.repeat(32)
const press = async ($: Engine, clock: Clock, id: string, wait: number) => {
  const s = await screen($)
  await pass(clock, wait)
  await s.ui.press({ key: `inbox:${id}:${YES}` })
  await pass(clock, 100)
}
const signed = (w: { files: Record<string, string> }, id: string) => w.files[`${F}/answers/${id}.json`] !== undefined

test('a press counts only some time after what is drawn was drawn there', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock, 9000) // it waits for long, and nobody drew it
  await press($, clock, ID, 1000)
  expect(signed(w, ID)).toBe(false)
  expect(w.toasts.join()).toContain('press again')
  await press($, clock, ID, 2600)
  expect(signed(w, ID)).toBe(true)
})

test('a request that goes leaves its place, and the one below does not move', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  w.files[file(B)] = raw(key, { id: B, input: { command: 'rm x' } })
  await pass(clock)
  const row = async () => (await screen($)).text.split('\n').indexOf('| command: rm x')
  const before = await row()
  expect(before).toBeGreaterThan(-1)
  delete w.files[file()]
  await pass(clock, 2000)
  const s = await screen($)
  expect(s.text).toContain('Withdrawn')
  expect(s.text).not.toContain('git push')
  // The two buttons of the first are no Text any more: a line stands for them.
  expect(await row()).toBe(before + 1)
  w.files[file()] = raw(key, { input: { command: 'rm y' } }) // the same id again
  await pass(clock, 2000)
  expect((await screen($)).text).not.toContain('rm y')
  delete w.files[file(B)]
  await pass(clock, 9000)
  expect((await screen($)).text).toContain('Withdrawn')
  await pass(clock, 3000)
  expect((await screen($)).text).not.toContain('Withdrawn')
})

test('a full list takes no new request, and moves none', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  const id = (n: number) => n.toString(16).padStart(32, '0')
  const session = (n: number) => `${n.toString(16).padStart(8, '0')}-2222-4333-8444-555555555555`
  const put = (n: number) => { w.files[file(id(n))] = raw(key, { id: id(n), session: session(n), input: { command: `echo ${n}.` } }) }
  put(1)
  await pass(clock)
  for (let n = 2; n <= 20; n++) put(n)
  await pass(clock)
  const rows = async () => {
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, scroll: { offset: 0, bodyRows: 200 } } })
    const out = (await ui.findAll({ type: 'Text' })).map(x => x.text)
    const buttons = (await ui.findAll({ type: 'Button' })).filter(x => x.key?.startsWith('inbox:')).length
    await ui.unmount()
    // Each request has its lines and one row more: two buttons, or an empty line in their place.
    const at = out.indexOf('| command: echo 20.')
    return { out, row: at + out.slice(0, at).filter(l => l.startsWith('| command')).length, buttons }
  }
  const before = await rows()
  expect(before.buttons).toBe(40)
  delete w.files[file(id(1))]
  put(21)
  await pass(clock, 3000)
  const after = await rows()
  expect(after.buttons).toBe(38)
  expect(after.out.join()).not.toContain('echo 21.')
  expect(after.out.join()).toContain('Withdrawn')
  expect(after.row).toBe(before.row)
})

test('a new request goes under the place of the last one that has just gone', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  delete w.files[file()]
  await pass(clock)
  w.files[file(B)] = raw(key, { id: B, name: 'AC-99' })
  await pass(clock)
  const { text } = await screen($)
  expect(text.indexOf('Withdrawn')).toBeGreaterThan(-1)
  expect(text.indexOf('AC-99')).toBeGreaterThan(text.indexOf('Withdrawn'))
})

test('a pane that moves by itself, over the prompt, has no buttons', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' } })
  expect((await ui.findAll({ type: 'Button' })).filter(b => b.key?.startsWith('inbox:'))).toEqual([])
  expect((await ui.findAll({ type: 'Text' })).map(t => t.text).join()).toContain('AC-12 (11111111), 4 lines: answer it in its window.')
  await ui.unmount()
})

test('after the computer slept a request that still waits is not taken for gone', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  w.times[file()] = clock.now()
  w.listWaits = [60_000]
  await pass(clock, 62_500)
  delete w.times[file()] // its worker writes it again
  await pass(clock, 8000)
  const { text } = await screen($)
  expect(text).toContain('git push')
  expect(text).not.toContain('Withdrawn')
})

test('while an answer is written no other press counts', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  w.files[file(B)] = raw(key, { id: B })
  await pass(clock)
  const s = await screen($)
  await pass(clock, 2000)
  w.writeWaits = 3000
  const first = s.ui.press({ key: `inbox:${ID}:${YES}` })
  await pass(clock, 1000)
  const second = s.ui.press({ key: `inbox:${B}:${YES}` })
  let isDone = false
  void Promise.all([first, second]).then(() => (isDone = true))
  for (let i = 0; i < 100 && !isDone; i++) await pass(clock, 500)
  expect(isDone).toBe(true)
  expect([signed(w, ID), signed(w, B)]).toEqual([true, false])
  expect((await screen($)).text).toContain(`Sent: ${YES}`)
})

test('one session has three requests in the pane at most', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  for (const c of ['1', '2', '3', '4', '5']) w.files[file(c.repeat(32))] = raw(key, { id: c.repeat(32) })
  w.files[file(B)] = raw(key, { id: B, session: SESSION.replace('1', '9'), name: 'AC-99' })
  await pass(clock)
  const { text } = await screen($)
  expect(text).toContain('ANSWER IS NEEDED  4')
  expect(text).toContain('AC-99')
})

test('a new request goes under the ones already drawn', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  const id = 'b'.repeat(32)
  w.files[file(id)] = raw(key, { id, name: 'AC-99' })
  w.times[file(id)] = clock.now() - 5000 // it says that it came first
  await pass(clock)
  const { text } = await screen($)
  expect(text.indexOf('AC-12')).toBeGreaterThan(-1)
  expect(text.indexOf('AC-99')).toBeGreaterThan(text.indexOf('AC-12'))
})

test('old, foreign and broken files are not drawn, and a request that nobody writes again goes', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file('c'.repeat(32))] = raw(key) // another id inside
  w.files[file('d'.repeat(32))] = '{'
  w.files[`${F}/asks/x.json`] = raw(key)
  w.files[file()] = raw(key)
  w.times[file()] = clock.now()
  await pass(clock)
  expect((await screen($)).text).toContain('ANSWER IS NEEDED  1')
  await pass(clock, 21_000)
  expect((await screen($)).text).not.toContain('ANSWER IS NEEDED')
})

test('only old files with a name of ours are taken away', async ($, on) => {
  const { w, clock } = await coordinator($, on)
  const mine = [file(), `${F}/answers/${ID}.json`]
  const others = [`${F}/answers/notes.txt`, `${F}/asks/notes.json`]
  for (const path of [...mine, ...others]) {
    w.files[path] = '{}'
    w.times[path] = clock.now() - 700_000
  }
  await pass(clock, 8000)
  expect(mine.map(p => w.files[p])).toEqual([undefined, undefined])
  expect(others.map(p => w.files[p])).toEqual(['{}', '{}'])
})

const view = async ($: Engine, bodyRows: number, more = {}) => {
  const ui = await $.ui.mount({ ...PANE, ...more, props: { ...PANE.props, scroll: { offset: 0, bodyRows }, ...(more as { props?: object }).props } } as never)
  const text = (await ui.findAll({ type: 'Text' })).map(x => x.text).join('\n')
  const buttons = (await ui.findAll({ type: 'Button' })).filter(b => b.key?.startsWith('inbox:')).map(b => b.key!)
  return { ui, text, buttons }
}

test('places that are over make room for the requests that had none', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  const ids = ['1', '2', '3', '4', '5'].map(c => c.repeat(32))
  for (const [i, id] of ids.entries()) {
    w.files[file(id)] = raw(key, { id, session: SESSION.replace('1', `${i}`), input: { command: 'a\n'.repeat(4) } })
    await pass(clock)
  }
  const first = await view($, 38)
  expect(first.buttons).toHaveLength(6)
  expect(first.text).toContain('2 only in their windows')
  await first.ui.unmount()
  for (const id of ids.slice(0, 3)) delete w.files[file(id)]
  await pass(clock, 5000)
  const soon = await view($, 38)
  expect(soon.buttons).toEqual([])
  await soon.ui.unmount()
  await pass(clock, 8000)
  const then = await view($, 38)
  expect(then.text).not.toContain('Withdrawn')
  expect(then.buttons).toHaveLength(4)
  await then.ui.press({ key: `inbox:${ids[3]}:${YES}` })
  expect(signed(w, ids[3]!)).toBe(false)
  await pass(clock, 2600)
  await then.ui.press({ key: `inbox:${ids[3]}:${YES}` })
  expect(signed(w, ids[3]!)).toBe(true)
})

test('another request of the same size, or another size of the pane, starts the lock anew', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  await (await view($, 40)).ui.unmount()
  await pass(clock, 2000)
  const small = await view($, 30)
  await small.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(false)
  await small.ui.unmount()
  delete w.files[file()]
  await pass(clock, 13_000)
  w.files[file(B)] = raw(key, { id: B })
  await pass(clock)
  const other = await view($, 30)
  await other.ui.press({ key: `inbox:${B}:${YES}` })
  expect(signed(w, B)).toBe(false)
})

test('a pane that was closed and opened again starts the lock anew', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  await (await view($, 40)).ui.unmount()
  const waiting = () => $.command.run({ command: 'waiting', args: '', origin: { kind: 'composer' }, presentation: 'transcript' } as never)
  await waiting()
  await waiting() // at once: no look at the panes in between
  await pass(clock, 100)
  const again = await view($, 40)
  await again.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(false)
  await pass(clock, 2600)
  await again.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
})

test('a pane that was behind another one is drawn anew, and starts the lock anew', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  await (await view($, 40)).ui.unmount()
  w.isBehind = true
  await pass(clock, 5000)
  const before = w.redraws
  w.isBehind = false
  await pass(clock)
  expect(w.redraws).toBe(before + 1)
  const again = await view($, 40)
  await again.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(false)
  await pass(clock, 2600)
  await again.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
})

/** One drawing that stays mounted, so that nothing but the engine's own steps draws it anew. */
async function drawnFor($: Engine, on: On, ms: number) {
  const out = await coordinator($, on)
  out.w.files[file()] = raw(out.key)
  await pass(out.clock)
  const { ui } = await view($, 40)
  await pass(out.clock, ms)
  let drawn = out.w.redraws
  const yes = async (id = ID) => {
    if (out.w.redraws > drawn) await ui.redraw() // the world beneath only counts what the engine would draw anew
    drawn = out.w.redraws
    await ui.press({ key: `inbox:${id}:${YES}` })
    return signed(out.w, id)
  }
  return { ...out, ui, yes }
}

test('a pane that was behind another one for a moment starts the lock anew', async ($, on) => {
  const { w, clock, yes } = await drawnFor($, on, 3000)
  w.isBehind = true
  await clock.advance(300)
  w.isBehind = false
  await clock.advance(300)
  expect(await yes()).toBe(false)
  await pass(clock, 2600)
  expect(await yes()).toBe(true)
})

test('a folder that does not answer hides no change of tab', async ($, on) => {
  const { w, clock, yes } = await drawnFor($, on, 3000)
  w.listWaits = [600_000]
  await pass(clock, 2000)
  w.isBehind = true
  await pass(clock, 50_000)
  expect(await yes()).toBe(false)
  w.isBehind = false
  await pass(clock, 300)
  expect(await yes()).toBe(false)
  await pass(clock, 2600)
  expect(await yes()).toBe(true)
})

test('a press that comes before the first look at a pane that is back does not count', async ($, on) => {
  const { w, clock, yes, ui } = await drawnFor($, on, 3000)
  w.isBehind = true
  await pass(clock, 1000)
  await ui.redraw() // drawn while it is behind
  await pass(clock, 5000)
  w.isBehind = false
  expect(await yes()).toBe(false)
})

test('a second screen that went and came back starts the lock anew, with the first one there all the time', async ($, on) => {
  const { w, clock } = await drawnFor($, on, 0)
  const desktop = () => $.ui.mount({ ...PANE, surface: 'desktop' } as never)
  await (await desktop()).unmount()
  await pass(clock, 600_000)
  const back = await desktop()
  await back.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(false)
  await pass(clock, 2600)
  await back.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
})

for (const [name, jump] of [['a computer that slept right after a drawing', 3_600_000], ['a clock that was set back', -60_000]] as const) {
  test(`${name} starts the lock anew`, async ($, on) => {
    const { w, clock, yes } = await drawnFor($, on, jump > 0 ? 0 : 3000)
    if (jump > 0) await clock.advance(300)
    w.jump = jump
    expect(await yes()).toBe(false)
    await clock.advance(300) // the first look since
    expect(await yes()).toBe(false)
    await pass(clock, 2600)
    expect(await yes()).toBe(true)
  })
}

test('a key held down never answers, and one press after it does', async ($, on) => {
  const { w, clock, key, yes, ui } = await drawnFor($, on, 2000)
  w.files[file(B)] = raw(key, { id: B })
  await until(clock, () => w.files[file(B)] !== undefined)
  await pass(clock, 1100)
  expect((await ui.findAll({ type: 'Button' })).some(b => b.key?.startsWith(`inbox:${B}`))).toBe(true)
  for (let i = 0; i < 40; i++) {
    expect(await yes(B)).toBe(false)
    await clock.advance(100)
  }
  await pass(clock, 2600)
  expect(await yes(B)).toBe(true)
})

test('a key whose first repeat comes late does not answer either', async ($, on) => {
  const { clock, key, w, yes } = await drawnFor($, on, 2000)
  w.files[file(B)] = raw(key, { id: B })
  await pass(clock, 1100)
  expect(await yes(B)).toBe(false)
  await pass(clock, 1800) // the longest delay that macOS offers
  expect(await yes(B)).toBe(false)
  await pass(clock, 2600)
  expect(await yes(B)).toBe(true)
})

test('a key that went down before the pane was seen to be back does not answer', async ($, on) => {
  const { w, clock, ui } = await drawnFor($, on, 3000)
  const press = async () => {
    await ui.press({ key: `inbox:${ID}:${YES}` })
    return signed(w, ID)
  }
  w.isBehind = true
  await clock.advance(300)
  w.isBehind = false
  expect(await press()).toBe(false)
  for (let i = 0; i < 18; i++) {
    await clock.advance(100)
    await ui.redraw()
  }
  expect(await press()).toBe(false)
  await clock.advance(1300)
  await ui.redraw()
  await clock.advance(1300)
  expect(await press()).toBe(true)
})

test('the press that takes a No back is not a Yes when its key is held', async ($, on) => {
  const { w, clock, ui } = await drawnFor($, on, 2000)
  const press = (option: string) => void ui.press({ key: `inbox:${ID}:${option}` })
  w.whoWaits = 1000
  press('No')
  await pass(clock, 300)
  for (let i = 0; i < 30; i++) {
    press(YES)
    await pass(clock, 100)
  }
  for (let i = 0; i < 400; i++) await clock.settle()
  await pass(clock, 1100)
  expect(signed(w, ID)).toBe(false)
})

for (const [name, id, option, isSent] of [
  ['a No takes back a Yes that is not sent yet', ID, 'No', false],
  ['the same button pressed twice sends one answer', ID, YES, true],
  ['a press on another request takes nothing back', B, YES, true],
] as const) {
  test(name, async ($, on) => {
    const { w, clock, key } = await coordinator($, on)
    w.files[file()] = raw(key)
    w.files[file(B)] = raw(key, { id: B })
    await pass(clock)
    const { ui } = await view($, 60)
    await pass(clock, 2000)
    w.whoWaits = 1000 // the switch is read first
    void ui.press({ key: `inbox:${ID}:${YES}` })
    await pass(clock, 300)
    void ui.press({ key: `inbox:${id}:${option}` })
    await pass(clock, 1000)
    await pass(clock, 1000)
    for (let i = 0; i < 400; i++) await clock.settle()
    expect(signed(w, ID)).toBe(isSent)
    expect(signed(w, B)).toBe(false)
  })
}

test('a key held down on one request does not answer the next one', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  w.files[file(B)] = raw(key, { id: B })
  await pass(clock)
  const { ui } = await view($, 60)
  await pass(clock, 3000)
  await ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
  await ui.redraw()
  await clock.advance(1800) // the engine moves the focus to the next button, and the first repeat comes
  await ui.press({ key: `inbox:${B}:${YES}` })
  expect(signed(w, B)).toBe(false)
  await clock.advance(2600)
  await ui.press({ key: `inbox:${B}:${YES}` })
  expect(signed(w, B)).toBe(true)
})

test('a board that is drawn anew after a quiet while, with everything in its place, takes a press at once', async ($, on) => {
  const { w, clock, ui } = await drawnFor($, on, 3000)
  await pass(clock, 5000)
  await ui.redraw()
  await clock.advance(200)
  await ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
})

test('a board that is drawn anew all the time still lets a request be answered', async ($, on) => {
  const { clock, yes } = await drawnFor($, on, 1000)
  for (let i = 0; i < 5; i++) {
    await $.session.receive(report('AC-12', `[AC-12] UPDATE: step ${i}`) as never)
    await pass(clock, 600)
  }
  expect(await yes()).toBe(true)
})

test('with the switch off since, no press counts and the pane says so', async ($, on) => {
  const { w, clock, yes, ui } = await drawnFor($, on, 3000)
  w.who = { ...who('coordinator'), inbox: '' }
  expect(await yes()).toBe(false)
  expect(w.toasts.join()).toContain('switched off')
  await pass(clock, 31_000)
  expect((await ui.findAll({ type: 'Text' })).map(t => t.text).join()).not.toContain('git push')
})

test('a switch that went off and on again starts the lock anew', async ($, on) => {
  const { w, clock, ui } = await drawnFor($, on, 3000)
  const isThere = async () => (await ui.findAll({ type: 'Button' })).some(b => b.key === `inbox:${ID}:${YES}`)
  const was = w.who
  w.who = { ...who('coordinator'), inbox: '' }
  await pass(clock, 31_000)
  await ui.redraw()
  expect(await isThere()).toBe(false)
  w.who = was
  w.files[file()] = w.files[file()]!
  for (let i = 0; i < 400 && !(await isThere()); i++) {
    await clock.advance(100)
    if (i % 10 === 9) await ui.redraw()
  }
  expect(await isThere()).toBe(true)
  await ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(false)
  await clock.advance(2600)
  await ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
})

test('a switch that cannot be read counts as off, also for a key that is still held when it can', async ($, on) => {
  const { w, clock, yes } = await drawnFor($, on, 3000)
  const was = w.who
  w.who = 'fails'
  expect(await yes()).toBe(false)
  w.who = was
  await clock.advance(500)
  expect(await yes()).toBe(false)
  await pass(clock, 2600)
  expect(await yes()).toBe(true)
})

test('a request that waits keeps the empty places above it, for as long as it waits', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  w.files[file(B)] = raw(key, { id: B, input: { command: 'rm x' } })
  await pass(clock)
  const row = async () => {
    const { ui, text } = await view($, 40)
    await ui.unmount()
    const lines = text.split('\n')
    // The buttons are no Text; the line in their place is.
    return { row: lines.indexOf('| command: rm x') + (text.includes('| command: git push') ? 1 : 0), text }
  }
  const before = await row()
  delete w.files[file()]
  await pass(clock, 15_000)
  const after = await row()
  expect(after.text).toContain('Withdrawn')
  expect(after.row).toBe(before.row)
})

test('the start of a local tool is heard, and that of a web or MCP tool is not', async ($, on) => {
  const { w, clock } = await connected($, on)
  const tools = ['Edit', 'Write', 'NotebookEdit', 'WebFetch', 'mcp__acme__send']
  for (const tool of tools) void dialog($, { tool_name: tool, tool_input: { at: tool } })
  await pass(clock)
  expect(asksNow(w)).toHaveLength(5)
  // Nothing beneath the mod runs them in a test; the mod has heard them by then, or never.
  for (const tool of tools) await $.tool.run({ tool, at: tool } as never).catch(() => {})
  await pass(clock)
  expect(asksNow(w).map(p => JSON.parse(w.files[p]!).tool).sort()).toEqual(['WebFetch', 'mcp__acme__send'])
})

test('where the whole tree scrolls, there are buttons only at its top', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  for (const [offset, n] of [[0, 2], [3, 0]] as const) {
    const { ui, text, buttons } = await view($, 40, { surface: 'desktop', props: { scroll: { offset, bodyRows: 40 } } })
    expect(buttons).toHaveLength(n)
    expect(text.includes('Scroll to the top')).toBe(n === 0)
    await ui.unmount()
  }
})

test('the block at the foot stays at the foot, under the requests', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { who: { ...who('coordinator'), status: true }, status: { title: 'TODAY', at: null, rows: [{ label: 'T', items: ['x'] }] } })
  await start($, clock)
  await until(clock, () => w.files[`${F}/public`] !== undefined)
  const heights = async () => {
    const { ui } = await view($, 40)
    const out = (await ui.findAll({ type: 'Box' })).map(b => (b.props as { minHeight?: number } | undefined)?.minHeight).filter(h => h !== undefined)
    await ui.unmount()
    return out
  }
  expect(await heights()).toEqual([39])
  w.files[file()] = raw(w.files[`${F}/public`]!)
  await pass(clock)
  expect(await heights()).toEqual([32])
})

test('the requests stand over a board that scrolls by itself', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  const { ui } = await screen($)
  const boxes = (await ui.findAll({ type: 'Box' })).filter(b => (b.props as { overflowY?: string } | undefined)?.overflowY === 'scroll')
  expect(boxes).toHaveLength(1)
  expect(boxes[0]!.text).not.toContain('git push')
  expect(boxes[0]!.text).toContain('working 0')
})

test('a very long request is one line of the board', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key, { input: { command: 'a\n'.repeat(20_000) } })
  await pass(clock)
  const { text, buttons } = await screen($)
  expect(text).toContain('AC-12 (11111111), 20004 lines: answer it in its window.')
  expect(buttons.filter(b => b.key?.startsWith('inbox:'))).toEqual([])
})

test('an answer pressed while the folder is read is not undone', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  w.files[file(B)] = raw(key, { id: B })
  await pass(clock, 1500)
  const again = await screen($)
  w.files[file('c'.repeat(32))] = raw(key, { id: 'c'.repeat(32) })
  w.listWaits = [3000]
  await pass(clock, 2000)
  await again.ui.press({ key: `inbox:${ID}:${YES}` })
  expect(signed(w, ID)).toBe(true)
  await pass(clock, 4000)
  expect((await screen($)).text).toContain(`Sent: ${YES}`)
})

test('after a sleep of an hour nothing that still waits is taken away', async () => {
  await begin()
  let now = 5_000_000
  let at = now
  const removed: string[] = []
  const text = raw(publicKeyOf())
  const $ = {
    clock: { now: async () => now },
    fs: {
      list: async (path: string) => (path.endsWith('/asks') ? [{ name: `${ID}.json`, kind: 'file', size: text.length, mtimeMs: at, isLink: false }] : []),
      read: async () => text,
      remove: async (path: string) => void removed.push(path),
    },
  } as never
  const first = await look($, F, [])
  expect(first).toHaveLength(1)
  now += 3_600_000
  expect(await look($, F, first)).toBe(first)
  now += 3000
  at = now // its worker writes it again
  expect(await look($, F, first)).toBe(first)
  expect(removed).toEqual([])
})

/** The owner says No in the pane to a request of AC-12, whose session the sweep lists as `more` says from then on. */
async function saidNo($: Engine, on: On, more: Record<string, unknown> = {}, request: Partial<Request> = {}, option = 'No', button = option) {
  const out = await coordinator($, on)
  const lists = (now: Record<string, unknown>) => void (out.w.sweep = swept(session('AC-12', { id: SESSION, ...now })))
  lists({ status: 'waiting', waitingFor: 'permission' })
  out.w.files[file()] = raw(out.key, request)
  await pass(out.clock)
  const { ui } = await screen($)
  await pass(out.clock, 2000)
  await ui.press({ key: `inbox:${ID}:${button}` })
  expect(JSON.parse(out.w.files[`${F}/answers/${ID}.json`]!).answer).toBe(option)
  delete out.w.files[file()]
  lists(more)
  return { ...out, lists, at: out.clock.now() }
}
const STOPPED = 'STOPPED BY YOUR NO'

test('a No from the pane leaves a row that waits for an order, until the session works again', async ($, on) => {
  const { clock, lists } = await saidNo($, on)
  await pass(clock, 12_000)
  let { text } = await screen($)
  expect(text).toContain(STOPPED)
  expect(text).toContain('Waits for an order. You said No to: Bash: git push')
  await pass(clock, 20 * 60_000)
  expect((await screen($)).text).toContain(STOPPED)
  lists({ status: 'busy' })
  await pass(clock, 31_000)
  expect((await screen($)).text).not.toContain(STOPPED)
  lists({})
  await pass(clock, 31_000)
  expect((await screen($)).text).not.toContain(STOPPED)
})

test('the row of a No names the command, whatever field comes first', async ($, on) => {
  const { clock } = await saidNo($, on, {}, { input: { description: 'List files', command: 'git push' } })
  await pass(clock, 12_000)
  expect((await screen($)).text).toContain('Bash: git push')
})

test('the row of a No goes when a turn came and went between two sweeps with no words', async ($, on) => {
  const { clock, lists, at } = await saidNo($, on, { updatedAt: NOW })
  await pass(clock, 12_000)
  await pass(clock, 31_000)
  expect((await screen($)).text).toContain(STOPPED)
  lists({ updatedAt: at + 40_000 })
  await pass(clock, 31_000)
  expect((await screen($)).text).not.toContain(STOPPED)
})

for (const [name, now] of [
  ['the owner wrote there', (at: number) => ({ ownerAt: at + 20_000 })],
  ['it said something since, in a turn that no sweep saw', (at: number) => ({ textAt: at + 20_000 })],
  ['it reported since', (at: number) => ({ report: { event: 'DONE', body: 'x', at: at + 20_000 } })],
  ['it parked', () => ({ status: 'parked' })],
] as const) {
  test(`the row of a No goes when ${name}`, async ($, on) => {
    const { clock, lists, at } = await saidNo($, on)
    await pass(clock, 12_000)
    expect((await screen($)).text).toContain(STOPPED)
    lists(now(at))
    await pass(clock, 31_000)
    expect((await screen($)).text).not.toContain(STOPPED)
  })
}

test('the row of a No goes with its session, but not because a sweep could not read it', async ($, on) => {
  const { w, clock } = await saidNo($, on)
  await pass(clock, 12_000)
  w.sweep = { ...swept(), unreadable: [7] } as never
  await pass(clock, 31_000)
  w.sweep = swept(session('AC-12', { id: SESSION }))
  await pass(clock, 31_000)
  expect((await screen($)).text).toContain(STOPPED)
  w.sweep = swept()
  await pass(clock, 31_000)
  w.sweep = swept(session('AC-12', { id: SESSION }))
  await pass(clock, 31_000)
  expect((await screen($)).text).not.toContain(STOPPED)
})

test('a No that did not stop the session leaves no row', async ($, on) => {
  const { clock, lists } = await saidNo($, on, { status: 'busy' })
  await pass(clock, 12_000)
  lists({})
  await pass(clock, 31_000)
  expect((await screen($)).text).not.toContain(STOPPED)
})

test('a sweep that began before the No was heard there takes nothing away', async ($, on) => {
  const { clock, lists } = await saidNo($, on, { status: 'waiting' })
  await $.command.run({ command: 'waiting', args: 'refresh', origin: { kind: 'composer' }, presentation: 'transcript' } as never)
  await pass(clock, 1000)
  lists({})
  await pass(clock, 12_000)
  expect((await screen($)).text).toContain(STOPPED)
})

test('the option No of a question leaves no row: its turn goes on', async ($, on) => {
  const { clock } = await saidNo($, on, {}, { tool: 'AskUserQuestion', input: { questions: [{ question: 'Go?', header: 'Go', multiSelect: false, options: [{ label: 'Go on', description: '' }, { label: 'No', description: '' }] }] } }, answerOf([{ pick: 'No' }]), '0:1')
  await pass(clock, 12_000)
  expect((await screen($)).text).not.toContain(STOPPED)
})

test('the coordinator settles the row of a No with a line of its own', async ($, on) => {
  const { clock } = await saidNo($, on)
  await pass(clock, 12_000)
  expect((await screen($)).text).toContain(STOPPED)
  await $.tool.call({ tool: 'mcp__aidex-coordinator__set_rows', rows: [{ session: 'AC-12', group: 'IDLE', line: 'left for tomorrow' }] } as never)
  expect((await screen($)).text).not.toContain(STOPPED)
})

test('the row of a No is kept with the conversation, for a restart of the coordinator', async ($, on) => {
  const { w, clock } = await saidNo($, on)
  await pass(clock, 12_000)
  const kept = (w.keeps.at(-1)!.value as { value: { stopped?: unknown[] } }).value
  expect(kept.stopped).toEqual([{ name: 'AC-12', id: SESSION, what: 'Bash: git push', at: expect.any(Number), isSeen: true, since: expect.any(Number) }])
})

test('after a restart the row of a No is there again', async ($, on) => {
  const stopped = [{ name: 'AC-12', id: SESSION, what: 'Bash: git push', at: NOW - 3_600_000, isSeen: true }]
  const { clock } = world(on, 'coordinator', {
    who: who('coordinator'), kept: { held: {}, marks: {}, lines: {}, known: ['AC-12'], stopped },
    sweep: swept(session('AC-12', { id: SESSION, textAt: NOW - 3_700_000 })),
  })
  await start($, clock)
  await pass(clock, 2000)
  expect((await screen($)).text).toContain(STOPPED)
})

test('a worker that is not connected has no buttons', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw('')
  await pass(clock)
  const s = await screen($)
  expect(s.text).toContain('Not connected')
  expect(s.buttons.filter(b => b.key?.startsWith('inbox:'))).toEqual([])
})

test('a changed public key is put back, but not by a coordinator that has a successor', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[`${F}/public`] = 'cd'.repeat(32)
  await pass(clock, 31_000)
  expect(w.files[`${F}/public`]).toBe(key)
  w.who = { ...who('coordinator'), coordinator: 'coordinator (2)' }
  w.files[`${F}/public`] = 'cd'.repeat(32)
  await pass(clock, 31_000)
  expect(w.files[`${F}/public`]).toBe('cd'.repeat(32))
})

test('what does not fit whole over the board has no buttons', async ($, on) => {
  const { w, clock, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  await pass(clock)
  const buttons = async (offset: number, bodyRows: number) => {
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, scroll: { offset, bodyRows } } })
    const n = (await ui.findAll({ type: 'Button' })).filter(b => b.key?.startsWith('inbox:')).length
    await ui.unmount()
    return n
  }
  expect(await buttons(0, 13)).toBe(2) // the words, the title, four lines, the buttons, an empty line, and five for the board
  expect(await buttons(0, 12)).toBe(0)
  expect(await buttons(9, 13)).toBe(2) // that is where the board stands, not the requests
})

async function connected($: Engine, on: On) {
  const k = newKey(), key = await publicOf(k), mine = await wordsOf(key)
  const out = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: key }, picks: () => mine })
  await start($, out.clock)
  const first = dialog($)
  let isOver = false
  void first.then(() => (isOver = true))
  await pass(out.clock)
  const asked = lastAsk(out.w)
  out.w.files[asked.path.replace('asks', 'answers')] = JSON.stringify({ answer: YES, mark: await sign(k, asked.text, YES) })
  await pass(out.clock, 2000)
  expect(isOver).toBe(false) // a signed Yes of a key that it does not trust yet
  expect(out.w.asked).toEqual([])
  await endTurn($, out.clock)
  await until(out.clock, () => out.w.asked.length > 0)
  expect(out.w.asked[0]!.options).toHaveLength(4)
  expect(out.w.asked[0]!.options).toContain(mine)
  expect(out.w.asked[0]!.options[0]).toBe('None of these')
  return { ...out, k, key }
}

test('a worker takes only the signed answer to its own request, from the key whose words he chose', async ($, on) => {
  const { w, clock, k, key } = await connected($, on)
  let got: unknown = null
  void dialog($).then(d => (got = d))
  await pass(clock)
  const asked = lastAsk(w)
  expect(JSON.parse(asked.text)).toMatchObject({ key, name: 'shop#40', tool: 'Bash', input: { command: 'git push' } })
  const path = asked.path.replace('asks', 'answers')
  for (const bad of ['{', 'null', JSON.stringify({ answer: YES }), JSON.stringify({ answer: YES, mark: await sign(newKey(), asked.text, YES) }),
    JSON.stringify({ answer: YES, mark: await sign(k, asked.text, 'No') }), JSON.stringify({ answer: YES, mark: await sign(k, `${asked.text} `, YES) })]) {
    w.files[path] = bad
    await pass(clock)
    expect(got).toBe(null)
  }
  w.files[path] = JSON.stringify({ answer: YES, mark: await sign(k, asked.text, YES) })
  await until(clock, () => got !== null)
  expect(got).toEqual({ decision: { behavior: 'allow' } })
  expect(w.files[asked.path]).toBe(undefined)
  expect(w.files[path]).toBe(undefined)
})

async function settled(c: Awaited<ReturnType<typeof connected>>, $: Engine, answer: string, more = {}) {
  let got: { decision?: { behavior: string; updatedInput?: unknown } } | null = null
  void dialog($, more).then(d => (got = d))
  await pass(c.clock)
  const asked = lastAsk(c.w)
  c.w.files[asked.path.replace('asks', 'answers')] = JSON.stringify({ answer, mark: await sign(c.k, asked.text, answer) })
  await until(c.clock, () => got !== null)
  return got!
}
const questions = [{ question: 'Which?', options: [{ label: 'A' }, { label: 'B' }] }]
const question = { tool_name: 'AskUserQuestion', tool_input: { questions } }

test('a No denies, and stops the turn as a No in its window does', async ($, on) => {
  expect((await settled(await connected($, on), $, 'No')).decision).toMatchObject({ behavior: 'deny', interrupt: true })
})

test('the option of a question is its answer', async ($, on) => {
  expect((await settled(await connected($, on), $, answerOf([{ pick: 'B' }]), question)).decision).toEqual({ behavior: 'allow', updatedInput: { questions, answers: { 'Which?': 'B' } } })
})

const both = [...questions, { question: 'And?', options: [{ label: 'C' }] }]
test('several questions are answered together, each with its own, and words of his own go whole', async ($, on) => {
  const words = 'not now: first "the other"\nthen this'
  const got = await settled(await connected($, on), $, answerOf([{ pick: 'A' }, { words }]), { tool_name: 'AskUserQuestion', tool_input: { questions: both } })
  expect(got.decision).toEqual({ behavior: 'allow', updatedInput: { questions: both, answers: { 'Which?': 'A', 'And?': words } } })
})

test('an answer to one of two questions answers nothing', async ($, on) => {
  expect(await settled(await connected($, on), $, answerOf([{ pick: 'A' }]), { tool_name: 'AskUserQuestion', tool_input: { questions: both } })).toEqual({})
})

test('a text that is no option of the question answers nothing', async ($, on) => {
  expect(await settled(await connected($, on), $, YES, question)).toEqual({})
})

const asksNow = (w: { files: Record<string, string> }) => Object.keys(w.files).filter(p => p.startsWith(`${F}/asks/`))

test('a Yes in its own window ends the wait: the tool runs, and nothing is asked in the pane any more', async ($, on) => {
  const { w, clock } = await connected($, on)
  void dialog($)
  void dialog($, { tool_input: { command: 'ls' } })
  void dialog($, question)
  await pass(clock)
  expect(asksNow(w)).toHaveLength(3)
  await $.tool.run({ tool: 'Bash', command: 'git push', agentId: 'a1' } as never)
  await pass(clock)
  expect(asksNow(w)).toHaveLength(3) // the same command of a subagent
  await $.tool.run({ tool: 'Bash', command: 'git push' } as never)
  await pass(clock)
  expect(asksNow(w).map(p => JSON.parse(w.files[p]!).input.command)).toEqual(['ls', undefined])
  // Nothing beneath the mod answers this one in a test; the mod has heard it by then.
  await $.tool.run({ tool: 'AskUserQuestion', questions, answers: { 'Which?': 'A' } } as never).catch(() => {})
  await pass(clock)
  expect(asksNow(w)).toHaveLength(1)
  await endTurn($, clock)
  await pass(clock)
  expect(asksNow(w)).toEqual([])
})

test('the request says why a hook asks, for that very call, and says so when it is not known', async ($, on) => {
  const { w, clock } = await connected($, on)
  const check = (command: string, verdict: unknown, more = {}) => {
    w.verdict = verdict
    return $.tool.check({ tool: 'Bash', input: { command }, tool_use_id: 't1', ...more } as never)
  }
  const why = async (command: string, more = {}) => {
    const before = w.writes.length
    void dialog($, { tool_input: { command }, ...more })
    await pass(clock)
    return JSON.parse(w.writes.slice(before).find(x => x.path.startsWith(`${F}/asks/`) && x.text.includes(command))!.text).why
  }
  const guard = { decision: 'ask', reason: 'prod guard: a deploy', hook: 'PreToolUse' }
  const engine = { decision: 'ask', reason: 'touch needs approval' }
  expect(await check('one', guard)).toEqual(guard)
  expect(await why('two')).toContain('not known')
  expect(await why('one')).toBe('prod guard: a deploy')
  await check('one', engine) // the same command later, and no hook asks now
  expect(await why('one')).toBe('')
})

test('a hook that asks with no reason, another plugin, and a long reason', async ($, on) => {
  const { w, clock } = await connected($, on)
  const why = async (command: string, verdict: unknown, more = {}, asked = {}) => {
    w.verdict = verdict
    await $.tool.check({ tool: 'Bash', input: { command }, ...more } as never)
    void dialog($, { tool_input: { command }, ...asked })
    await pass(clock)
    return JSON.parse(w.writes.find(x => x.path.startsWith(`${F}/asks/`) && x.text.includes(command))!.text).why
  }
  const id = { tool_use_id: 't1' }
  expect(await why('silent', { decision: 'ask', hook: 'PreToolUse' }, id)).toBe('it gave no reason')
  expect(await why('other', { decision: 'ask', plugin: 'acme', reason: 'mine' }, { ...id, agentId: 'a1' }, { agent_id: 'a1' })).toBe('plugin acme: mine')
  expect(await why('long', { decision: 'ask', reason: 'x'.repeat(2000), hook: 'PreToolUse' }, id)).toBe('x'.repeat(400) + ' [cut]')
})

test('a question that no check was heard for says so too, and the end of a subagent keeps the reasons of the others', async ($, on) => {
  const { w, clock } = await connected($, on)
  const of = (word: string) => asksNow(w).map(p => JSON.parse(w.files[p]!)).find(r => JSON.stringify(r.input).includes(word)).why
  void dialog($, { tool_name: 'AskUserQuestion', tool_input: { questions: [{ question: 'Which?', header: 'H', multiSelect: false, options: [{ label: 'A', description: '' }, { label: 'B', description: '' }] }] } })
  await pass(clock)
  expect(of('Which?')).toContain('not known')
  w.verdict = { decision: 'ask', reason: 'prod guard', hook: 'PreToolUse' }
  await $.tool.check({ tool: 'Bash', input: { command: 'mine' }, tool_use_id: 't1' } as never)
  await $.turn.complete({ answer: 'Done.', isAborted: false, agentId: 'a1' } as never)
  await pass(clock)
  void dialog($, { tool_input: { command: 'mine' } })
  await pass(clock)
  expect(of('mine')).toBe('prod guard')
})

test('a reason ends with its turn, and a query of another plugin leaves none', async ($, on) => {
  const { w, clock } = await connected($, on)
  const guard = { decision: 'ask', reason: 'prod guard', hook: 'PreToolUse' }
  w.verdict = guard
  await $.tool.check({ tool: 'Bash', input: { command: 'asked' } } as never) // no call behind it
  void dialog($, { tool_input: { command: 'asked' } })
  await pass(clock)
  expect(JSON.parse(w.files[asksNow(w)[0]!]!).why).toContain('not known')
  await $.tool.check({ tool: 'Bash', input: { command: 'later' }, tool_use_id: 't2' } as never)
  await endTurn($, clock)
  await pass(clock)
  void dialog($, { tool_input: { command: 'later' } })
  await pass(clock)
  expect(asksNow(w).map(p => JSON.parse(w.files[p]!)).find(r => r.input.command === 'later').why).toContain('not known')
})

test('a hook beneath that denies has the last word, and nothing is asked in the pane', async ($, on) => {
  const { w, clock } = await connected($, on)
  const before = w.writes.length
  w.beneath = { decision: { behavior: 'deny', message: 'no' } }
  let got: unknown = null
  void dialog($).then(d => (got = d))
  await pass(clock)
  expect(got).toEqual({ decision: { behavior: 'deny', message: 'no' } })
  expect(w.writes.slice(before).filter(x => x.path.startsWith(F))).toEqual([])
})

test('a hook beneath that blocks with no decision has the last word too', async ($, on) => {
  const { w, clock } = await connected($, on)
  const before = w.writes.length
  w.beneath = { block: 'policy' }
  let got: unknown = null
  void dialog($).then(d => (got = d))
  await pass(clock)
  expect(got).toEqual({ block: 'policy' })
  expect(w.writes.slice(before).filter(x => x.path.startsWith(F))).toEqual([])
})

test('a dialog that was allowed before the pane heard of it is never asked there', async ($, on) => {
  const { w, clock } = await connected($, on)
  w.whoWaits = 2000
  void dialog($)
  await pass(clock)
  await $.tool.run({ tool: 'Bash', command: 'git push' } as never)
  const before = w.writes.length
  await pass(clock, 5000)
  expect(w.writes.slice(before).filter(x => x.path.startsWith(`${F}/asks/`))).toEqual([])
})

test('the words are not asked while a subagent has a dialog open', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: await publicOf(newKey()) } })
  await start($, clock)
  void dialog($, { agent_id: 'a1', agent_type: 'Explore' })
  await pass(clock)
  expect(JSON.parse(lastAsk(w).text).agent).toBe('Explore')
  await endTurn($, clock)
  for (let i = 0; i < 400; i++) await clock.settle()
  expect(w.asked).toEqual([])
})

test('the words are not asked over a turn that began meanwhile, but after it', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: await publicOf(newKey()) } })
  await start($, clock)
  void dialog($)
  await pass(clock)
  await $.turn.complete({ answer: 'Done.', isAborted: false } as never)
  await $.turn.start({ text: 'next', turnId: 't2' } as never)
  await pass(clock, 3000)
  for (let i = 0; i < 400; i++) await clock.settle()
  expect(w.asked).toEqual([])
  await endTurn($, clock)
  await until(clock, () => w.asked.length === 1)
})

test('a worker that was open when the switch went off asks nothing in the pane any more', async ($, on) => {
  const { w, clock } = await connected($, on)
  w.who = { ...who('worker'), inbox: '' }
  const before = w.writes.length
  let got: unknown = null
  void dialog($).then(d => (got = d))
  await pass(clock, 3000)
  expect(w.writes.length).toBe(before)
  expect(got).toEqual({})
})

test('with the switch off since the dialog, the words are not asked', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: await publicOf(newKey()) } })
  await start($, clock)
  void dialog($)
  await pass(clock)
  w.who = { ...who('worker'), inbox: '' }
  await endTurn($, clock)
  for (let i = 0; i < 20_000 && w.asked.length === 0; i++) await (i % 20 === 0 ? pass(clock, 100) : clock.settle())
  expect(w.asked).toEqual([])
})

test('a failure leaves the dialog in its window', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: 'ab'.repeat(32) }, writesFail: true })
  await start($, clock)
  expect(await dialog($)).toEqual({})
  expect(w.logs.join()).toContain('answered here only')
})

test('other words than those of the coordinator connect nothing, and a new need asks again', async ($, on) => {
  const { w, clock } = world(on, 'worker', { who: who('worker'), files: { [`${F}/public`]: await publicOf(newKey()) } })
  await start($, clock)
  for (const n of [1, 2]) {
    void dialog($)
    await pass(clock)
    expect(JSON.parse(lastAsk(w).text).key).toBe('')
    await endTurn($, clock)
    await until(clock, () => w.asked.length === n)
  }
  await endTurn($, clock)
  expect(w.asked).toHaveLength(2) // nothing needed him in that turn
})

const ASKED = { tool: 'AskUserQuestion', input: { questions: [{ question: 'Which?', options: [{ label: 'A' }, { label: 'B' }] }, { question: 'And?', options: [{ label: 'C' }, { label: 'Back' }] }] } }
const at = (step: number, i: number | string) => `inbox:${ID}:${step}:${i}`
const fieldOf = async (s: Awaited<ReturnType<typeof screen>>) => (await s.ui.findAll({ type: 'Input' }))[0]!.key!
const sent = (w: { files: Record<string, string> }) => w.files[`${F}/answers/${ID}.json`]
async function asks($: Engine, on: On, more: Partial<Request> = ASKED) {
  const c = await coordinator($, on)
  const asked = raw(c.key, more)
  c.w.files[file()] = asked
  await pass(c.clock)
  /** What is there, once the lock of a press is over; the worker goes on waiting. */
  const ready = async () => {
    for (let i = 0; i < 3; i++) {
      c.w.files[file()] = asked
      delete c.w.times[file()]
      await pass(c.clock)
      if (i === 0) await screen($)
    }
    return screen($)
  }
  await screen($)
  return { ...c, asked, ready }
}

test('each question of a dialog is chosen in the pane, and only the last press sends, all of them signed together', async ($, on) => {
  const { w, key, asked, ready } = await asks($, on)
  let s = await ready()
  expect(s.text).toContain('question 1 of 2: Which?')
  await s.ui.press({ key: at(0, 1) })
  s = await ready()
  expect(s.text).toContain('question 2 of 2: And?')
  expect(s.text).not.toContain('Which?')
  await s.ui.input({ key: at(1, 'words'), text: '  no, D instead\nand soon ' })
  s = await ready()
  expect(s.text).toContain('| YOUR ANSWER: B')
  expect(s.text).toContain('| YOUR WORDS: no, D instead\n+ and soon')
  expect(sent(w)).toBe(undefined)
  await s.ui.press({ key: at(2, 0) })
  const out = JSON.parse(sent(w)!)
  expect(out.answer).toBe(answerOf([{ pick: 'B' }, { words: 'no, D instead\nand soon' }]))
  expect(await isSigned(key, asked, out.answer, out.mark)).toBe(true)
  s = await screen($)
  expect(s.text).toContain('Sent: 2 answers')
  expect(s.text).not.toContain('YOUR WORDS')
})

test('Back takes the last answer away, and an option that is called Back is an option', async ($, on) => {
  const { w, ready } = await asks($, on)
  await (await ready()).ui.press({ key: at(0, 0) })
  await (await ready()).ui.press({ key: at(1, 1) })
  let s = await ready()
  expect(s.text).toContain('| YOUR ANSWER: Back')
  await s.ui.press({ key: at(2, 1) })
  s = await ready()
  expect(s.text).toContain('question 2 of 2')
  await expect(s.ui.press({ key: at(1, 2) })).rejects.toThrow() // the screen of before, with other answers
  await s.ui.press({ key: at(3, 2) })
  expect((await ready()).text).toContain('question 1 of 2')
  expect(sent(w)).toBe(undefined)
})

test('a key held down chooses for one question only, and sends nothing', async ($, on) => {
  const { w, clock, ready } = await asks($, on)
  await (await ready()).ui.press({ key: at(0, 0) })
  for (let i = 0; i < 30; i++) {
    await pass(clock, 200)
    const s = await screen($)
    expect(s.text).toContain('question 2 of 2')
    await s.ui.press({ key: at(1, 0) })
  }
  expect((await screen($)).text).toContain('question 2 of 2')
  expect(sent(w)).toBe(undefined)
})

test('words for a question alone are shown before they are sent', async ($, on) => {
  const { w, ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  let s = await ready()
  await s.ui.input({ key: at(0, 'words'), text: 'Neither' })
  expect(sent(w)).toBe(undefined)
  s = await ready()
  expect(s.text).toContain('| YOUR WORDS: Neither')
  await s.ui.press({ key: at(1, 0) })
  expect(JSON.parse(sent(w)!).answer).toBe(answerOf([{ words: 'Neither' }]))
})

test('empty words choose nothing, and words that do not fit whole are not kept', async ($, on) => {
  const { w, ready } = await asks($, on)
  for (const text of ['  ', 'x'.repeat(2001), 'a\n'.repeat(60) + 'a']) {
    const s = await ready()
    await s.ui.input({ key: await fieldOf(s), text })
    expect((await ready()).text).toContain('question 1 of 2')
  }
  expect(w.toasts).toHaveLength(2)
})

test('a press on another button takes back the answers that are on their way', async ($, on) => {
  const { w, clock, ready } = await asks($, on)
  await (await ready()).ui.press({ key: at(0, 0) })
  await (await ready()).ui.press({ key: at(1, 0) })
  const s = await ready()
  w.whoWaits = 2000 // the switch is read before anything is signed
  const first = s.ui.press({ key: at(2, 0) })
  await clock.settle()
  const second = s.ui.press({ key: at(2, 1) })
  await pass(clock, 3000)
  await Promise.all([first, second])
  expect(sent(w)).toBe(undefined)
})

/** A question over a request of another session, which both go on waiting until `gone`. */
async function above($: Engine, on: On) {
  const c = await asks($, on)
  const other = raw(c.key, { id: B, session: SESSION.replace('1', '2') })
  const live = new Set([ID, B])
  const beat = async (ms: number) => {
    for (const [id, text] of [[ID, c.asked], [B, other]] as const) {
      if (live.has(id)) c.w.files[file(id)] = text
      else delete c.w.files[file(id)]
      delete c.w.times[file(id)]
    }
    await pass(c.clock, ms)
    return screen($)
  }
  for (let i = 0; i < 4; i++) await beat(1000)
  return { ...c, live, beat }
}

test('an Enter that chooses nothing still counts as a press: held down, it answers nothing below', async ($, on) => {
  const { w, clock, live, beat } = await above($, on)
  live.delete(ID)
  await beat(900)
  const ui = (await screen($)).ui
  const t0 = clock.now()
  await ui.input({ key: at(0, 'words'), text: '' })
  let s = await screen($)
  while (!s.text.includes('Withdrawn')) s = await beat(100)
  expect(clock.now() - t0).toBeLessThan(700)
  while (clock.now() - t0 < 2300) s = await beat(100)
  await s.ui.press({ key: `inbox:${B}:${YES}` })
  expect(w.files[`${F}/answers/${B}.json`]).toBe(undefined)
  for (let i = 0; i < 3; i++) s = await beat(1000)
  await s.ui.press({ key: `inbox:${B}:${YES}` })
  expect(w.files[`${F}/answers/${B}.json`]).not.toBe(undefined)
})

for (const text of ['no wait '.repeat(300), 'no\n'.repeat(60) + 'no']) {
  test(`words that are too many here still take back an answer on its way, ${text.length}`, async ($, on) => {
    const { w, clock, ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
    const s = await ready()
    w.whoWaits = 2000
    const press = s.ui.press({ key: at(0, 0) })
    await clock.settle()
    await s.ui.input({ key: at(0, 'words'), text })
    await pass(clock, 3000)
    await press
    expect(sent(w)).toBe(undefined)
  })
}

test('questions whose answers fit in the pane but not in the room that is left have no buttons at all', async ($, on) => {
  const long = [0, 1, 2].map(i => ({ question: `${i}${'x'.repeat(74 * 8)}`, options: [{ label: 'A' }] }))
  const { ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions: long } })
  const s = await ready()
  expect(s.text).toContain('question 1 of 3')
  expect(s.text).toContain('No buttons for this one')
  expect(s.buttons.filter(b => b.key?.startsWith('inbox:'))).toEqual([])
})

test('the field for words has its rows, and what stands below is placed under all of it', async ($, on) => {
  const { beat } = await above($, on)
  await (await beat(500)).ui.unmount()
  const both = async (bodyRows: number) => {
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, scroll: { offset: 0, bodyRows } } })
    const keys = (await ui.findAll({ type: 'Button' })).map(b => b.key ?? '')
    await ui.unmount()
    return [keys.some(k => k.startsWith(`inbox:${ID}`)), keys.some(k => k.startsWith(`inbox:${B}`))]
  }
  expect(await both(24)).toEqual([true, true]) // two, eleven (six lines, two options, two of the field, an empty one), six, and five for the board
  expect(await both(23)).toEqual([true, false])
})

test('an option pressed with words left in the field sends nothing and says so', async ($, on) => {
  const { w, ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  let s = await ready()
  await s.ui.input({ key: at(0, 'words'), text: 'only if', kind: 'change' })
  await s.ui.press({ key: at(0, 0) })
  expect(sent(w)).toBe(undefined)
  expect(w.toasts.join()).toContain('words')
  await s.ui.input({ key: at(0, 'words'), text: '', kind: 'change' })
  s = await ready()
  await s.ui.press({ key: at(0, 0) })
  expect(JSON.parse(sent(w)!).answer).toBe(answerOf([{ pick: 'A' }]))
})

test('a choice counts only over the answers that its screen showed, and goes with its request', async () => {
  let now = NOW
  const files: Record<string, string> = {}
  const $ = { clock: { now: async () => now }, fs: { list: async (d: string) => Object.keys(files).filter(f => f.startsWith(d)).map(f => ({ kind: 'file', name: f.slice(d.length + 1), size: 9, mtimeMs: now })), read: async (f: string) => files[f]!, remove: async () => {} } } as never
  await begin()
  const later = () => {
    for (let i = 0; i < 10; i++) {
      now += 500
      sighted(true, now)
      placed('terminal', [ID], 'x', now)
    }
  }
  files[file()] = raw(publicKeyOf(), ASKED)
  let all = await look($, F, [])
  expect(all).toHaveLength(1)
  later()
  expect(await give($, 'terminal', ID, [], { pick: 'A' })).toBe('kept')
  later()
  expect(await give($, 'terminal', ID, [], { pick: 'B' })).toBe('early') // from a screen that had not seen the first
  expect(givenTo(ID).given).toEqual([{ pick: 'A' }])
  delete files[file()]
  for (let i = 0; i < 12; i++) {
    now += 2000
    all = await look($, F, all)
  }
  expect(all).toEqual([])
  expect(givenTo(ID).given).toEqual([])
})

test('a key held down on a row of the board answers nothing above it', async ($, on) => {
  const c = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  c.w.sweep = swept(session('AC-5', { asks: [{ group: 'owner', text: 'NEEDS-OWNER: look', at: NOW }] }))
  for (let i = 0; i < 12; i++) await c.ready()
  let s = await c.ready()
  const t0 = c.clock.now()
  await s.ui.press({ key: 'open:AC-5' })
  await pass(c.clock, 1700)
  s = await screen($)
  expect(c.clock.now() - t0).toBeLessThan(2400)
  await s.ui.press({ key: at(0, 0) })
  expect(sent(c.w)).toBe(undefined)
  await (await c.ready()).ui.press({ key: at(0, 0) })
  expect(sent(c.w)).not.toBe(undefined)
})

test('words that were refused are in the field again, and so are those not sent when the pane comes back', async ($, on) => {
  const { w, ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  const field = async (s: Awaited<ReturnType<typeof screen>>) => {
    const f = (await s.ui.findAll({ type: 'Input' }))[0]!
    return { key: f.key!, value: (f.props as { value?: string }).value }
  }
  let s = await ready()
  const long = 'only if '.repeat(300)
  let key = (await field(s)).key
  await s.ui.input({ key, text: long }) // the terminal empties a field at Enter
  let now = await field(await screen($))
  expect(now.value).toBe(long)
  expect(now.key).not.toBe(key) // a field of its own, or the surface would keep the empty one
  s = await screen($)
  await s.ui.input({ key: now.key, text: 'tomorrow' }) // too soon
  now = await field(await screen($))
  expect(now.value).toBe('tomorrow')
  s = await ready()
  await s.ui.input({ key: (await field(s)).key, text: 'half a', kind: 'change' })
  w.isBehind = true
  await ready()
  w.isBehind = false
  s = await ready()
  now = await field(s)
  expect(now.value).toBe('half a')
  await s.ui.input({ key: now.key, text: 'half a day' })
  expect((await ready()).text).toContain('| YOUR WORDS: half a day')
})

test('words that an Enter did not keep still hold the options, until the field is emptied', async ($, on) => {
  const { w, ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  await (await ready()).ui.input({ key: at(0, 'words'), text: 'only if '.repeat(300) })
  await (await ready()).ui.press({ key: at(0, 0) })
  expect(sent(w)).toBe(undefined)
  const s = await ready()
  await s.ui.input({ key: await fieldOf(s), text: '', kind: 'change' })
  await (await ready()).ui.press({ key: at(0, 0) })
  expect(sent(w)).not.toBe(undefined)
})

test('words in the field of one screen are not forgotten for what is typed on another', () => {
  typing('terminal', ID, 0, 'only if')
  typing('mobile', ID, 0, 'x')
  typing('mobile', ID, 0, '')
  expect([isTyping('terminal', ID), isTyping('mobile', ID)]).toEqual([true, false])
  typing('terminal', ID, 0, ' ')
  expect(isTyping('terminal', ID)).toBe(false)
})

/** The module alone: the harness raises no key. */
let hour = NOW
async function alone() {
  await begin()
  let now = (hour += 3_600_000)
  const files: Record<string, string> = {}
  const $ = { clock: { now: async () => now }, fs: { write: async (path: string, text: string) => void (files[path] = text) } } as never
  const wait = (ids: string[], layout: string, ms = 3000) => {
    for (const end = now + ms; now < end; now += 250) {
      sighted(true, now)
      placed('terminal', ids, layout, now)
    }
    sighted(true, now)
  }
  return { $, files, wait, now: () => now }
}

test('an Enter counts only on the button that the owner moved the keyboard to, a click on any', async () => {
  const [first, other, third] = ['f', 'b', 'c'].map(c => c.repeat(32)) as [string, string, string]
  const { $, files, wait, now } = await alone()
  const yes = (id: string) => answer($, F, 'terminal', id, raw(publicKeyOf(), { id }), YES, [], `inbox:${id}:Yes`, 'heard', async () => true)
  const press = async (id: string) => {
    wait([first, other], `${now()}`)
    keyed(now())
    return yes(id)
  }
  wait([first, other], 'x')
  aimed(`inbox:${first}:0:words`)
  keyed(now())
  expect(await give($, 'terminal', first, [], { words: 'a bird' })).toBe('kept') // the field: what is typed there is his
  expect(await press(other)).toBe('early') // the field is gone, and the keyboard fell on the Yes of another (seen live)
  wait([first, other], 'y')
  keyed(now())
  expect(await give($, 'terminal', first, [{ words: 'a bird' }], 'back', `inbox:${first}:1:1`)).toBe('early') // nor another one of the same request
  for (const element of ['open:AC-5', `inbox:${other}:No`, undefined]) {
    aimed(element)
    expect(await press(other)).toBe('early')
  }
  wait([first, other], 'z')
  aimed(`inbox:${first}:No`)
  keyed() // heard, and its time is not known yet
  expect(await yes(other)).toBe('early')
  expect(files).toEqual({})
  aimed(`inbox:${other}:Yes`)
  expect(await press(other)).toBe('sent')
  wait([third], 'z')
  expect(await yes(third)).toBe('sent')
})

test('answers that were taken back on one screen are not sent from another that still shows them', async () => {
  const { $, files, wait } = await alone()
  const id = 'd'.repeat(32)
  const given = [{ pick: 'A' }]
  wait([id], 'x')
  expect(await give($, 'terminal', id, [], given[0]!)).toBe('kept')
  wait([id], 'x')
  expect(await give($, 'terminal', id, given, 'back')).toBe('kept')
  wait([id], 'x')
  expect(await answer($, F, 'terminal', id, raw(publicKeyOf(), { id }), answerOf(given), given, 'x', 'heard', async () => true)).toBe('early')
  expect(files).toEqual({})
})

test('what is typed in the field of a question before does not count for this one', async () => {
  const { $, wait } = await alone()
  const id = 'e'.repeat(32)
  wait([id], 'x')
  await give($, 'terminal', id, [], { pick: 'A' })
  typing('terminal', id, 0, 'late')
  expect(isTyping('terminal', id)).toBe(false)
  typing('terminal', id, 1, 'now')
  expect(isTyping('terminal', id)).toBe(true)
})

test('words not sent are in the field again after the request had no room', async ($, on) => {
  const { ready } = await asks($, on, { tool: 'AskUserQuestion', input: { questions } })
  let s = await ready()
  await s.ui.input({ key: await fieldOf(s), text: 'half a', kind: 'change' })
  await s.ui.unmount()
  const small = await view($, 12)
  expect(small.text).toContain('answer it in its window')
  await small.ui.unmount()
  s = await ready()
  const field = (await s.ui.findAll({ type: 'Input' }))[0]!
  expect((field.props as { value?: string }).value).toBe('half a')
  expect(field.key).not.toBe(at(0, 'words'))
})

test('a field that is away becomes another one once, and only on its own surface', () => {
  const id = '9'.repeat(32)
  typing('terminal', id, 0, 'half a')
  typing('mobile', id, 0, 'b')
  for (let i = 0; i < 3; i++) drawnField('mobile', id, false)
  expect(fieldIn('terminal', id)).toMatchObject({ nth: 0, held: undefined })
  expect(fieldIn('mobile', id)).toMatchObject({ nth: 1, held: 'b' })
  for (let i = 0; i < 3; i++) drawnField('mobile', id, true)
  drawnField('mobile', id, false)
  expect(fieldIn('mobile', id)).toMatchObject({ nth: 2, held: 'b' })
})

test('words that were taken out do not come back, and what is typed last is what comes back', () => {
  const id = '8'.repeat(32)
  const awayAndBack = (late?: string) => {
    drawnField('terminal', id, false)
    if (late !== undefined) typing('terminal', id, 0, late)
    drawnField('terminal', id, true)
  }
  typing('terminal', id, 0, 'only after Monday')
  awayAndBack()
  typing('terminal', id, 0, '')
  awayAndBack()
  expect(fieldIn('terminal', id).held).toBe('')
  expect(isTyping('terminal', id)).toBe(false)
  typing('terminal', id, 0, 'ab')
  awayAndBack('abc')
  expect(fieldIn('terminal', id)).toMatchObject({ text: 'abc', held: 'abc' })
})

test('with the keyboard in the pane, no press that sends at once counts on a button that the owner had not gone to', async ($, on) => {
  const { clock, w, key } = await coordinator($, on)
  w.files[file()] = raw(key)
  for (let i = 0; i < 2; i++) await pass(clock)
  const press = async (isFocused: boolean) => {
    const { ui } = await view($, 40, { props: { isFocused } })
    w.files[file()] = raw(key)
    delete w.times[file()]
    for (let i = 0; i < 3; i++) await pass(clock)
    await ui.press({ key: `inbox:${ID}:${YES}` })
    await ui.unmount()
    return sent(w) !== undefined
  }
  expect(await press(true)).toBe(false) // no key was heard, and it may have been one
  expect(w.toasts.at(-1)).toContain('press Esc')
  expect(w.toasts.at(-1)).toContain('wait three seconds')
  expect(await press(false)).toBe(true)
})

test('with the keyboard in the pane, a choice and its sending count only in the request that the owner went to', async () => {
  const [mine, other] = ['7', '6'].map(c => c.repeat(32)) as [string, string]
  const { $, files, wait, now } = await alone()
  const step = () => wait([mine, other], `${now()}`)
  const send = (id: string, given: { pick: string }[]) => answer($, F, 'terminal', id, raw(publicKeyOf(), { id }), answerOf(given), given, `inbox:${id}:1:0`, 'request', async () => true)
  aimed(`inbox:${other}:0:words`) // typing there; that request ends, and the keyboard falls on a button of `mine`
  step()
  expect(await give($, 'terminal', mine, [], { pick: 'A' }, `inbox:${mine}:0:0`, 'request')).toBe('early')
  step()
  expect(await give($, 'terminal', mine, [], { pick: 'A' }, `inbox:${mine}:0:0`)).toBe('kept') // the keyboard is in the prompt: a click
  step()
  expect(await send(mine, [{ pick: 'A' }])).toBe('early')
  expect(files).toEqual({})
  step()
  aimed(`inbox:${mine}:0:words`)
  expect(await send(mine, [{ pick: 'A' }])).toBe('sent')
})
