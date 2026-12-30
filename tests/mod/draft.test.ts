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

  await box($).change({ text: '', cursor: 0, origin: { kind: 'clear' } })
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me empty'])

  // There before the plugin was loaded.
  w.box = 'old'
  await clock.advance(60_000)
  expect(said()).toEqual(['/config/drafts/me text'])
})

test('nobody but a worker says it', async ($, on) => {
  const { w, clock } = world(on, 'coordinator')
  w.who = { ...(w.who as object), drafts: '/config/drafts' }
  await start($, clock)
  await clock.advance(120_000)
  expect(w.writes).toEqual([])
})
