import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

import { start, world } from './world'

// The types of the test kit leave these two events of the prompt box out; the engine has them.
const box = ($: Engine) => $.prompt as unknown as Record<'edit' | 'change', (e: object) => Promise<unknown>>
const edit = ($: Engine, text: string, start: number, end: number, inputText: string) =>
  box($).edit({ text, cursor: start, start, end, inputText, origin: { kind: 'composer' } })

test('a worker says each minute whether its prompt box is empty, and never what is in it', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), drafts: '/config/drafts' }
  const said = () => w.writes.splice(0).map(f => `${f.path} ${f.text}`)
  await start($, clock)
  expect(said()).toEqual(['/config/drafts/me empty'])

  // Written in the box, which something else covers when it is read.
  await edit($, '', 0, 0, 'secret')
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])

  await edit($, 'secret', 0, 6, '')
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me empty'])

  await box($).change({ text: 'recalled', cursor: 0, origin: { kind: 'history' } })
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])

  // Sent: the box is emptied before the engine says that it was sent, or after.
  const clear = () => box($).change({ text: '', cursor: 0, origin: { kind: 'clear' } })
  const send = () => $.prompt.submit({ text: 'recalled', origin: { kind: 'composer' }, wait: false })
  for (const steps of [[clear, send], [send, clear]]) {
    await edit($, '', 0, 0, 'recalled')
    for (const step of steps) await step()
    await clock.advance(60_000)
    expect(said()).toEqual(['/config/drafts/me empty'])
  }

  // Put aside: out of the box, and not sent. It comes back by the engine's hand.
  await edit($, '', 0, 0, 'later')
  await clear()
  await edit($, '', 0, 0, 'x')
  await edit($, 'x', 0, 1, '')
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])
  // A completion that was taken is of the engine too.
  await edit($, '', 0, 0, '/mo')
  await box($).change({ text: '/model', cursor: 6, origin: { kind: 'engine' } })
  await edit($, '/model', 0, 6, '')
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])
  await box($).change({ text: 'later', cursor: 0, origin: { kind: 'engine' } })
  await edit($, 'later', 0, 5, '')
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me empty'])

  // A command of the owner's may raise no prompt.submit.
  await edit($, '', 0, 0, '/config')
  await clear()
  await $.command.run({ command: 'config', args: '', origin: { kind: 'composer' } } as never)
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me empty'])

  // There before the plugin was loaded.
  w.box = 'old'
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])
})

test('a text written before a reload of the plugin counts, and a folder that cannot be written is said once', async ($, on) => {
  const { w, clock } = world(on, 'worker')
  w.who = { ...(w.who as object), drafts: '/config/drafts' }
  on('state.get', { plugin: 'aidex-coordinator', key: 'draft' } as const, () =>
    ({ value: { value: { shape: 'draft-1', value: { isWritten: true, isAside: false } }, version: 1 } }) as never)
  await start($, clock)
  expect(w.writes.map(f => f.text)).toEqual(['text'])

  w.writesFail = true
  await clock.advance(180_000)
  expect(w.logs.filter(l => l.includes('will stay'))).toHaveLength(1)
})

test('nobody but a worker says it', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  w.who = { ...(w.who as object), drafts: '/config/drafts' }
  await start($, clock)
  await clock.advance(120_000)
  expect(w.writes).toEqual([])
})
