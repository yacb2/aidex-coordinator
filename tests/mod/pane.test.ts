import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

import { EMPTY, applyReport, applyRows, applySweep, keptOf } from '../../hooks/pane/board'
import type { Board } from '../../types'
import { EVENTS, NOW, PANE, ownDay, report, screen, session, start, swept, world } from './world'

const ask = (group: string, text: string, at: number) => ({ group, text, at })
const at = (min: number) => NOW - min * 60_000
const command = ($: Engine, args: string) => {
  const input = { command: 'waiting', args, origin: { kind: 'composer' }, presentation: 'transcript' }
  return $.command.run(input as never) as Promise<{ text?: string }>
}
const panel = (runs: string[][], verb: string, arg?: string) =>
  runs.filter(a => a[3] === verb && (arg === undefined || a[4] === arg))

test('a coordinator gets the pane: what waits on the owner, by section, then counts', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', {
    sweep: swept(
      session('shop#40', { asks: [ask('owner', 'NEEDS-OWNER: a go', at(5))] }),
      session('AC-12', { asks: [ask('owner', 'PAGE-READY: round 2', at(50))] }),
      session('robin', { status: 'busy' }),
      session('acme web', { status: 'parked', waitsOn: ['a message'] }),
      session('acme api', { report: { event: 'POSTED', body: 'review up', at: at(9) } }),
      session('acme doc'),
    ),
    day: ownDay([{ where: 'shop#7', at: at(20), url: 'https://example.test/7', text: 'your review is asked' }]),
  })
  await start($, clock)

  expect(w.commands).toEqual(['waiting'])
  expect(w.tools).toEqual(['set_rows'])
  const { text } = await screen($)
  const order = ['shop#40', 'AC-12', 'shop#7'].map(n => text.indexOf(n))
  expect(order.every(i => i >= 0)).toBe(true)
  expect([...order].sort((a, b) => a - b)).toEqual(order)
  expect(text).toContain('working 1 · waiting on others 1 · parked 1 · idle 1')
  expect(w.opens.at(-1)).toEqual({ id: 'waiting', title: 'Waiting on you · 3' })
  expect(w.inits[0]!.env).toEqual({ CLAUDE_PROJECT_DIR: '/work/acme' })
})

for (const kind of ['worker', 'named', 'none']) {
  test(`a ${kind} session gets no pane, no command and no tool`, async ($, on) => {
    const { w, clock } = world(on, kind)
    await start($, clock)
    await clock.advance(10 * 60_000)

    expect([w.opens, w.commands, w.tools]).toEqual([[], [], []])
    expect(panel(w.runs, 'data')).toHaveLength(0)
  })
}

test('a panel.py that fails registers nothing', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { who: 'fails' })
  await start($, clock)

  expect([w.opens, w.commands, w.tools]).toEqual([[], [], []])
})

test('the kind is asked again while unknown, and once known the pane opens', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  const found = w.who
  w.who = { kind: 'none' }
  await start($, clock)
  expect(w.opens).toEqual([])
  w.who = found
  await $.turn.complete({ answer: 'ok', durationMs: 1, isAborted: false, turnId: 't', reason: 'answer' })
  await clock.settle()

  expect(w.opens[0]!.id).toBe('waiting')
  await $.turn.complete({ answer: 'ok', durationMs: 1, isAborted: false, turnId: 'u', reason: 'answer' })
  await clock.settle()
  expect(panel(w.runs, 'who')).toHaveLength(2)
  expect(w.commands).toEqual(['waiting'])
})

test('the start of the session waits on nothing', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { whoWaits: 60_000 })
  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })

  expect(w.opens).toEqual([])
})

test('both sources failing are named, and nothing is called quiet', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: { error: 'sweep: no ps' }, day: { error: 'day: no profile' } })
  await start($, clock)
  const { text } = await screen($)

  expect(text).toContain('Sessions could not be read: sweep: no ps')
  expect(text).toContain('The day could not be read: day: no profile')
  expect(text).not.toContain('Nothing waits on you')
  expect(text).toContain('not everything could be read')
})

test('a panel.py that dies is named too', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: 'fails', day: 'fails' })
  await start($, clock)
  const { text } = await screen($)

  expect(text).toContain('Sessions could not be read: boom')
  expect(text).toContain('The day could not be read: boom')
})

test('what day could not look at is named', async ($, on) => {
  const { clock } = world(on, 'coordinator', { day: ownDay([], ['GitHub: the profile names no code_owners']) })
  await start($, clock)
  const { text } = await screen($)

  expect(text).toContain('not looked at: GitHub: the profile names no code_owners')
  expect(text).not.toContain('Nothing waits on you')
})

test('with everything read and nothing open, nothing waits, and before it was read it does not say so', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweepWaits: 1000 })
  await start($, clock)
  expect((await screen($)).text).toContain('Reading')
  await clock.advance(1000)

  expect((await screen($)).text).toContain('Nothing waits on you')
})

test('a list that could not be read again says how old it is', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('AC-12', { asks: [ask('owner', 'PAGE-READY: x', at(5))] })) })
  await start($, clock)
  w.sweep = { error: 'ps gone' }
  await clock.advance(5 * 60_000)
  const { text } = await screen($)

  expect(text).toContain('AC-12')
  expect(text).toContain('The session list is 5 min old')
})

test('a sweep still running is not started again', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweepWaits: 100_000 })
  await start($, clock)
  await clock.advance(90_000)

  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(1)
})

test('sessions are read every 30 s and the day every 2 min', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  await start($, clock)
  await clock.advance(120_000)

  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(5)
  expect(panel(w.runs, 'data', 'day')).toHaveLength(2)
})

test('a report that arrives is shown at once, in the words of the project', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  const before = w.runs.length
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-ROBIN: push of the fix'))

  const { text } = await screen($)
  expect(text).toContain('push of the fix')
  expect(text).toContain('YOUR DECISION  1')
  expect(w.runs.length).toBe(before)
  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 1')
})

test('a report quoted inside a message adds nothing', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  await $.session.receive(report('shop#40', 'As you wrote:\n[shop#40] NEEDS-OWNER: quoted'))

  expect((await screen($)).text).not.toContain('quoted')
})

test('an update does not settle an open question, DONE does', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: a go'))
  await $.session.receive(report('shop#40', '[shop#40] UPDATE: rebased'))
  expect((await screen($)).text).toContain('a go')
  await $.session.receive(report('shop#40', '[shop#40] DONE: merged'))

  expect((await screen($)).text).not.toContain('a go')
})

test('DONE stays while the sweep still holds the older question', async ($, on) => {
  const report5 = { event: 'NEEDS-OWNER', body: 'a go', at: at(5) }
  const old = session('shop#40', { asks: [ask('owner', 'NEEDS-OWNER: a go', at(5))], report: report5 })
  const { clock } = world(on, 'coordinator', { sweep: swept(old) })
  await start($, clock)
  await $.session.receive(report('shop#40', '[shop#40] DONE: merged'))
  await clock.advance(30_000)

  expect((await screen($)).text).not.toContain('a go')
})

test('after the owner wrote there, what the sweep says of it wins', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: a go'))
  w.sweep = swept(session('shop#40', { ownerAt: NOW + 1000 }))
  await clock.advance(30_000)

  expect((await screen($)).text).not.toContain('a go')
})

test('HANDOFF and RESUMED move a row to the successor', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: swept(session('robin'), session('robin (2)'), session('acme'), session('acme (2)')) })
  await start($, clock)
  await $.session.receive(report('robin', '[robin] NEEDS-OWNER: first ask'))
  await $.session.receive(report('robin', '[robin] HANDOFF: -> robin (2)'))
  await $.session.receive(report('acme', '[acme] NEEDS-OWNER: second ask'))
  await $.session.receive(report('acme (2)', '[acme (2)] RESUMED: from acme'))
  const { buttons } = await screen($)

  expect(buttons.map(b => b.key)).toEqual(['open:robin (2)', 'open:acme (2)'])
})

test('set_rows corrects a row, a newer report outranks it, and a wrong row is refused', async ($, on) => {
  const asks = [ask('maybe', 'its last text ends in a question', at(5))]
  const { clock } = world(on, 'coordinator', { sweep: swept(session('shop#40', { asks })) })
  await start($, clock)
  const set = (group: unknown, line = 'just a status') =>
    $.tool.call({ tool: 'mcp__aidex-coordinator__set_rows', rows: [{ session: 'shop#40', group, line }] })
  expect((await set('LATER')).deny).toContain('rows[0].group')
  await set('WAITING_ON_OTHERS')
  let text = (await screen($)).text
  expect(text).not.toContain('ends in a question')
  expect(text).toContain('waiting on others 1')
  await clock.advance(1000)
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: newer'))
  text = (await screen($)).text
  expect(text).toContain('newer')
  await set(null)

  expect((await screen($)).text).not.toContain('newer')
})

// A process of the coordinator that ended left its corrections in the conversation; the next one starts from them.
const old = (rows: Record<string, unknown>[], heard = '') => {
  const board = applySweep(EMPTY, swept(session('shop#40'), session('robin'), session('gone')), at(60))
  return keptOf((applyRows(applyReport(board, heard, EVENTS, at(50)), rows, at(40)) as { board: Board }).board)
}

test('what the coordinator settled or wrote is kept with the conversation, without the session list', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40', { asks: [ask('owner', 'PAGE-READY: round 2', at(5))] })) })
  await start($, clock)
  await $.tool.call({ tool: 'mcp__aidex-coordinator__set_rows', rows: [{ session: 'shop#40', group: 'PARKED', line: 'answered' }] })
  const count = w.keeps.length
  await clock.advance(5 * 60_000)
  const kept = (w.keeps.at(-1)!.value as { value: Record<string, any> }).value

  expect(w.keeps).toHaveLength(count)
  expect(w.keeps.every(k => k.lasts === 'transcript')).toBe(true)
  expect(Object.keys(kept).sort()).toEqual(['held', 'known', 'lines', 'marks'])
  expect(kept.lines['shop#40'].group).toBe('PARKED')
  expect(kept.marks['shop#40'].question).toBe(NOW)
})

test('after a restart what was settled stays settled, a line keeps its words and a closed session its question', async ($, on) => {
  const { clock } = world(on, 'coordinator', {
    kept: old(
      [{ session: 'shop#40', group: 'PARKED', line: 'answered' }, { session: 'robin', group: 'NEEDS_YOU', line: 'say yes or no' }],
      '[gone] NEEDS-OWNER: a go for gone',
    ),
    sweep: swept(
      session('shop#40', { status: 'parked', asks: [ask('owner', 'PAGE-READY: round 2', at(45))] }),
      session('robin', { asks: [ask('owner', 'NEEDS-OWNER: raw words', at(45))] }),
    ),
  })
  await start($, clock)
  const { text } = await screen($)

  expect(text).not.toContain('round 2')
  expect(text).toContain('say yes or no')
  expect(text).not.toContain('raw words')
  expect(text).toContain('a go for gone')
})

test('after a restart what was asked later than the correction is drawn', async ($, on) => {
  const { clock } = world(on, 'coordinator', {
    kept: old([{ session: 'shop#40', group: 'PARKED', line: 'answered' }]),
    sweep: swept(session('shop#40', { asks: [ask('owner', 'PAGE-READY: round 3', at(39))] })),
  })
  await start($, clock)

  expect((await screen($)).text).toContain('round 3')
})

const setRow = ($: Engine, group: string, line: string) =>
  $.tool.call({ tool: 'mcp__aidex-coordinator__set_rows', rows: [{ session: 'shop#40', group, line }] })

test('what cannot be kept is logged once, and the row, the title and the answer go on', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', {
    keepFails: true, sweep: swept(session('shop#40'), session('robin', { asks: [ask('owner', 'NEEDS-OWNER: a go', at(5))] })),
  })
  await start($, clock)
  const out = await setRow($, 'NEEDS_YOU', 'say yes or no')
  await clock.advance(5 * 60_000)

  expect(JSON.stringify(out)).toContain('Set 1 rows.')
  expect((await screen($)).text).toContain('say yes or no')
  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 2')
  expect(w.logs.filter(l => l.includes('too long'))).toHaveLength(1)
})

test('of two changes at once, the newer is the one kept', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  w.keptWaits = [2_000]
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: a go'))
  const later = setRow($, 'PARKED', 'answered')
  await clock.advance(3_000)
  await later
  await clock.settle()

  expect(JSON.stringify(w.keeps.at(-1)!.value)).toContain('answered')
})

test('a line taken away before the first sweep ends does not come back with it', async ($, on) => {
  const { clock } = world(on, 'coordinator', {
    kept: old([{ session: 'shop#40', group: 'NEEDS_YOU', line: 'say yes or no' }]), sweep: swept(session('shop#40')), sweepWaits: 5_000,
  })
  await start($, clock)
  expect((await screen($)).text).toContain('say yes or no')
  await $.tool.call({ tool: 'mcp__aidex-coordinator__set_rows', rows: [{ session: 'shop#40', group: null }] })
  await clock.advance(6_000)

  expect((await screen($)).text).not.toContain('say yes or no')
})

test('what comes back after the session is known, as at a resume inside the process, is taken by the next sweep', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')), sweepWaits: 5_000 })
  await start($, clock)
  w.kept = old([{ session: 'shop#40', group: 'NEEDS_YOU', line: 'say yes or no' }])
  await clock.advance(6_000)

  expect((await screen($)).text).toContain('say yes or no')
})

test('of two changes at once, the title counts the newer', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40'), session('robin')) })
  await start($, clock)
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: a go'))
  await clock.settle()
  w.keptWaits = [2_000]
  await $.session.receive(report('shop#40', '[shop#40] DONE: x'))
  await clock.settle()
  await $.session.receive(report('robin', '[robin] NEEDS-OWNER: another go'))
  await clock.advance(3_000)

  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 1')
})

test('text of a session is only text, and a row opens its window', async ($, on) => {
  const nasty = 'see ](javascript:alert(1)) **bold** [x](file:///etc/hosts)'
  const asks = [ask('owner', `${nasty}\u001b[31m\u202e`, at(5))]
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('a](javascript:x)\u202e', { asks })) })
  await start($, clock)
  const { ui, text } = await screen($)

  expect(text).toContain(nasty)
  expect(text).not.toContain('\u001b')
  expect(text).not.toContain('\u202e')
  expect(await ui.findAll({ type: 'Markdown' })).toHaveLength(0)
  await ui.press({ key: 'open:a](javascript:x)' })
  expect(w.runs.at(-1)!.slice(2)).toEqual([expect.stringContaining('/scripts/window.py'), 'attach', 'a](javascript:x)\u202e'])
})

test('a window that cannot be opened says why', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', {
    sweep: swept(session('shop#40', {
      status: 'waiting', waitingFor: 'permission', asks: [ask('owner', 'a dialog is open: permission', at(1))],
    })),
    windowFails: 'window: no window_commands',
  })
  await start($, clock)
  const { ui, text } = await screen($)
  expect(text).toContain('PERMISSION')
  await ui.press({ key: 'open:shop#40' })

  expect(w.toasts.join()).toContain('window: no window_commands')
})

test('a link opens only as the web address that was checked', async ($, on) => {
  const row = (url: string, text: string) => ({ where: 'shop#7', at: at(1), url, text })
  const { w, clock } = world(on, 'coordinator', {
    day: ownDay([
      row('https://example.test/a_(b) c)', 'a title](javascript:alert(1))'),
      row('javascript:alert(1)', 'a script'),
      row('file:///etc/hosts', 'a file'),
      row('not an address', 'nothing'),
    ]),
  })
  await start($, clock)
  const { ui, buttons } = await screen($)

  expect(buttons).toHaveLength(1)
  await ui.press({ key: buttons[0]!.key! })
  expect(w.runs.at(-1)).toEqual(['open', 'https://example.test/a_(b)%20c)'])
})

test("a day command's classes are drawn in its order, and an old one says so", async ($, on) => {
  const app = {
    at: new Date(at(25)).toISOString(),
    classes: [
      { id: 'later', label: 'No rush', rows: [{ text: 'file the note', session: 'acme' }] },
      { id: 'blocks', rows: [{ text: 'sign the page', url: 'http://example.test/p' }] },
      { id: 'waiting', rows: [{ text: 'an answer from robin' }] },
    ],
  }
  const { clock } = world(on, 'coordinator', {
    sweep: swept(
      session('acme', { asks: [ask('maybe', 'named above?', at(40))] }),
      session('other', { asks: [ask('owner', 'PAGE-READY: not named', at(8))] }),
    ),
    day: { app },
  })
  await start($, clock)
  const { text } = await screen($)

  expect(text).toContain('The day list is 25 min old')
  expect(text.indexOf('NO RUSH')).toBeLessThan(text.indexOf('BLOCKS'))
  expect(text.indexOf('file the note')).toBeLessThan(text.indexOf('sign the page'))
  expect(text).not.toContain('named above')
  expect(text).toContain('not named')
  expect(text).not.toContain('an answer from robin')
  expect((await screen($)).buttons.map(b => b.text)).toContain('http://example.test/p')
  expect(text).toContain('waiting on others 1')
})

test('a fresh day list says nothing about its age', async ($, on) => {
  const { clock } = world(on, 'coordinator', { day: { app: { at: new Date(at(1)).toISOString(), classes: [] } } })
  await start($, clock)

  expect((await screen($)).text).not.toContain('min old')
})

test('plain text of a day command is shown as it is', async ($, on) => {
  const { clock } = world(on, 'coordinator', { day: { lines: ['Waits on you: 1', '- shop#7: [look](javascript:x)'] } })
  await start($, clock)
  const { text } = await screen($)

  expect(text).toContain('- shop#7: [look](javascript:x)')
  expect(text).not.toContain('Nothing waits on you')
})

const busyAndAsking = swept(session('AC-12', { status: 'busy' }), session('acme', { asks: [ask('owner', 'x', at(1))] }))

test('tab marks go to tags.sh only where it exists', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: busyAndAsking })
  await start($, clock)
  expect(w.runs.filter(a => a[0] === 'sh')).toHaveLength(0)
})

test('tab marks are sent once while they do not change', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: busyAndAsking })
  w.who = { ...(w.who as object), tags: '/work/win/tags.sh' }
  await start($, clock)
  await clock.advance(60_000)
  const sent = w.runs.filter(a => a[0] === 'sh')

  expect(sent.length).toBeGreaterThan(0)
  expect(sent.at(-1)!.slice(0, 2)).toEqual(['sh', '/work/win/tags.sh'])
  expect(JSON.parse(sent.at(-1)![2]!)).toEqual({ 'AC-12': 'WORK', acme: 'YOU' })
  const count = sent.length
  await clock.advance(30_000)
  expect(w.runs.filter(a => a[0] === 'sh')).toHaveLength(count)
})

test('to-do tools exist only with a todo_command, and call it through panel.py', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { todo: args => (args[0] === 'close' ? { error: 'no such id' } : { id: 3, closed: [] }) })
  w.who = { ...(w.who as object), todo: true }
  await start($, clock)

  expect(w.tools).toEqual(['set_rows', 'add_todo', 'close_todo'])
  expect(panel(w.runs, 'todo', 'check')).toHaveLength(1)
  const added = await $.tool.call({ tool: 'mcp__aidex-coordinator__add_todo', text: 'call acme' })
  expect(added.deny).toBeUndefined()
  expect(JSON.parse(panel(w.runs, 'todo', 'add')[0]![5]!)).toEqual({ text: 'call acme', session: 'coordinator' })
  expect((await $.tool.call({ tool: 'mcp__aidex-coordinator__add_todo', text: '  ' })).deny).toContain('text')
  expect((await $.tool.call({ tool: 'mcp__aidex-coordinator__close_todo', id: 9, by: 'owner' })).deny).toBe('no such id')
  expect(JSON.parse(panel(w.runs, 'todo', 'close')[0]![5]!)).toEqual({ id: 9, by: 'owner' })
  await clock.advance(120_000)
  expect(panel(w.runs, 'todo', 'check')).toHaveLength(2)
})

test('/waiting closes and opens the pane, and refresh reads again', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  await start($, clock)
  const run = (args: string) => command($, args)
  expect((await run('')).text).toBe('Pane closed.')
  const before = panel(w.runs, 'data').length
  expect((await run('refresh')).text).toBe('Refreshed.')
  expect(panel(w.runs, 'data').length).toBe(before + 2)
  expect((await run('nonsense')).text).toContain('Usage')
  expect(PANE.requestId).toBe(w.opens[0]!.id)
})

test('a button that reached the drawing with another scheme opens nothing', async ($, on) => {
  const item = { text: 't', label: null, named: [], session: null, url: 'javascript:alert(1)', at: null, meta: '' }
  on('state.get', () => ({
    value: {
      value: {
        shape: 'board-4',
        value: {
          held: {}, marks: {}, lines: {}, sessions: [], known: [], detached: [], missed: [], sweptAt: null, sweepError: null, dayError: null,
          day: { isApp: true, items: [item], waiting: 0, unread: 0, lines: [], unavailable: [], at: null, notice: null },
        },
      },
      version: 1,
    },
  }) as never)
  const { w } = world(on, 'coordinator')
  const { ui, buttons } = await screen($)
  await ui.press({ key: buttons[0]!.key! })

  expect(w.runs).toEqual([])
})

test('two rows with one address are both drawn', async ($, on) => {
  const row = (text: string) => ({ where: 'shop#7', at: at(1), url: 'https://example.test/7', text })
  const { clock } = world(on, 'coordinator', { day: ownDay([row('one'), row('two')]) })
  await start($, clock)

  expect(new Set((await screen($)).buttons.map(b => b.key)).size).toBe(2)
})

test('every button has a key of its own, whatever its section', async ($, on) => {
  const app = { classes: ['x', 'y'].map(id => ({ id, rows: [{ text: id, session: 'a' }] })) }
  const { clock } = world(on, 'coordinator', { sweep: swept(session('a', { asks: [ask('owner', 'a go', at(5))] })), day: { app } })
  await start($, clock)
  const keys = (await screen($)).buttons.map(b => b.key)

  expect([keys.length, new Set(keys).size]).toEqual([3, 3])
})

test('what an app reports as not counted is a notice', async ($, on) => {
  const { clock } = world(on, 'coordinator', { day: { app: { classes: [], count: null, line: 'the sweep is down' } } })
  await start($, clock)

  expect((await screen($)).text).toContain('the sweep is down')
})

test('a sweep that was skipped is not run right after the slow one', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweepWaits: 100_000 })
  await start($, clock)
  await clock.advance(100_000)
  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(1)
  await clock.advance(20_000)

  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(2)
})

test('a refresh asked during a read follows it', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweepWaits: 1000 })
  await start($, clock)
  const done = command($, 'refresh')
  await clock.settle()
  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(1)
  await clock.advance(1000)
  await clock.advance(1000)
  await done

  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(2)
})

test("the end of a coordinator's turn reads the sessions at once", async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  await start($, clock)
  await $.turn.complete({ answer: 'ok', durationMs: 1, isAborted: false, turnId: 't', reason: 'answer' })
  await clock.settle()

  expect(panel(w.runs, 'data', 'sessions')).toHaveLength(2)
})

test('a to-do that the check closed reads the day again', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { todo: () => ({ closed: [3] }) })
  w.who = { ...(w.who as object), todo: true }
  await start($, clock)

  expect(panel(w.runs, 'data', 'day')).toHaveLength(2)
})

test('only a message of another session to the main loop is a report', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  await start($, clock)
  const message = report('shop#40', '[shop#40] NEEDS-OWNER: a go')
  await $.session.receive({ ...message, origin: { kind: 'task-notification' } })
  await $.session.receive({ ...message, agentId: 'a1' })

  expect((await screen($)).text).not.toContain('a go')
})

test('a worker keeps nothing of what it receives', async ($, on) => {
  let writes = 0
  on('state.set', () => {
    writes += 1
    return { value: { version: 1 } } as never
  })
  const { clock } = world(on, 'worker')
  await start($, clock)
  await $.session.receive(report('robin', '[robin] NEEDS-OWNER: x'))

  expect(writes).toBe(0)
})

test('blocks are drawn after what waits on the owner, and are not counted', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', {
    sweep: swept(session('b', { asks: [ask('blocked', 'BLOCKED: port', at(50))] }), session('a', { asks: [ask('owner', 'a go', at(5))] })),
  })
  await start($, clock)
  const { text } = await screen($)

  expect(text.indexOf('a go')).toBeLessThan(text.indexOf('BLOCKED  1'))
  expect(text.indexOf('BLOCKED  1')).toBeLessThan(text.indexOf('BLOCKED: port'))
  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 1')
})

test('what a closed session left open is drawn after the rest, and leaves the count', async ($, on) => {
  const live = [session('a', { asks: [ask('owner', 'a go', at(5))] }), session('c', { asks: [ask('blocked', 'BLOCKED: port', at(5))] })]
  const { w, clock } = world(on, 'coordinator', { sweep: swept(...live, session('b', { asks: [ask('owner', 'a colour', at(50))] })) })
  await start($, clock)
  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 2')
  w.sweep = swept(...live)
  await clock.advance(5 * 60_000)

  const { text } = await screen($)
  const order = ['a go', 'BLOCKED: port', 'LEFT OPEN BY CLOSED SESSIONS', 'a colour'].map(t => text.indexOf(t))
  expect(order.every(i => i >= 0)).toBe(true)
  expect([...order].sort((x, y) => x - y)).toEqual(order)
  expect(w.opens.at(-1)!.title).toBe('Waiting on you · 1')
})

test('with only a block, the pane does not say that nothing waits', async ($, on) => {
  const { clock } = world(on, 'coordinator', { sweep: swept(session('b', { asks: [ask('blocked', 'BLOCKED: port', at(5))] })) })
  await start($, clock)

  expect((await screen($)).text).not.toContain('Nothing waits on you')
})

test('a parked row has no window: pressing it says how to wake it', async ($, on) => {
  const rows = [
    session('acme web', { status: 'parked', error: 'no such change' }),
    session('it\'s "$x"', { status: 'waking', error: 'no slot' }),
  ]
  const { w, clock } = world(on, 'coordinator', { sweep: swept(...rows) })
  await start($, clock)
  const { ui, text } = await screen($)
  expect(text).toContain('Park error: no such change')
  await ui.press({ key: 'open:acme web' })
  await ui.press({ key: 'open:it\'s "$x"' })

  expect(w.runs.filter(a => String(a[2]).endsWith('window.py'))).toEqual([])
  const toasts = w.toasts.map(t => JSON.parse(t).text ?? t).join('\n')
  expect(toasts).toContain('/scripts/watch.py wake "acme web"')
  expect(toasts).toContain(`/scripts/watch.py wake 'it'\\''s "$x"'`)
})

test('a report does not wait for the tab marks', async ($, on) => {
  const { w, clock } = world(on, 'coordinator', { sweep: swept(session('shop#40')) })
  w.who = { ...(w.who as object), tags: '/work/win/tags.sh' }
  await start($, clock)
  w.tagsWaits = 60_000
  let isDelivered = false
  const sent = $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: a go')).then(() => {
    isDelivered = true
  })
  await clock.settle()
  expect(isDelivered).toBe(true)
  await clock.advance(60_000)
  await sent
})

test('a report that arrives before the kind is known is applied once it is', async ($, on) => {
  const { clock } = world(on, 'coordinator', { whoWaits: 1000, sweep: swept(session('shop#40')) })
  await start($, clock)
  await $.session.receive(report('shop#40', '[shop#40] NEEDS-OWNER: early'))
  await clock.advance(1000)

  expect((await screen($)).text).toContain('early')
})

test('/waiting in another session is left to the engine', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  await start($, clock)

  expect((await command($, 'refresh')).text).toBe('beneath')
  expect(w.runs.filter(a => a[3] === 'data')).toEqual([])
})

test('the day is given more time than panel.py gives day.py', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  await start($, clock)
  const i = w.runs.findIndex(a => a[3] === 'data' && a[4] === 'day')

  expect((w.inits[i] as { timeoutMs: number }).timeoutMs).toBeGreaterThan(240_000)
})
