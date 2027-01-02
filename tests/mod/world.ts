// The engine beneath the mod: panel.py and the other commands are answered from `world`, every call is written down.
import { mock } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

export const NOW = Date.parse('2026-01-05T12:00:00Z')

export const EVENTS: Record<string, string> = {
  'NEEDS-OWNER': 'NEEDS-OWNER', 'PAGE-READY': 'PAGE-READY', BLOCKED: 'BLOCKED', POSTED: 'POSTED', UPDATE: 'UPDATE', DONE: 'DONE',
  'NEEDS-TOOL': 'NEEDS-TOOL', 'OWNER-TURN': 'OWNER-TURN', RESUMED: 'RESUMED', HANDOFF: 'HANDOFF', FOUND: 'FOUND',
  'NEEDS-ROBIN': 'NEEDS-OWNER',
}

export type World = {
  who: Record<string, unknown> | 'fails'
  whoWaits: number
  sweep: unknown
  day: unknown
  status: unknown
  sweepWaits: number
  address: (to: string) => { to: string; coordinator: boolean }
  todo: (args: string[]) => unknown
  delivered: boolean
  windowFails: string
  /** The sessions whose window attend.py could not bring, and why. */
  attendFails: Record<string, string>
  whoFailures: number
  tagsWaits: number
  /** What an earlier process of the coordinator left in the conversation, until this one writes it; null for none. */
  kept: unknown
  keeps: { value: unknown; lasts?: string }[]
  keepFails: boolean
  /** Milliseconds that each next read of what is kept takes. */
  keptWaits: number[]
  runs: string[][]
  inits: { cwd?: string; env?: Record<string, string> }[]
  sends: { to: string; text: string }[]
  opens: { id: string; title: string }[]
  commands: string[]
  tools: string[]
  logs: string[]
  toasts: string[]
  notices: unknown
  prompts: string[]
  dropsPrompts: boolean
  dropsOwner: boolean
  /** What the prompt box says when it is read, and every file written. */
  box: string
  writes: { path: string; text: string }[]
  writesFail: boolean
  files: Record<string, string>
  /** When each file was written; what is not here was written now. */
  times: Record<string, number>
  /** Milliseconds that each write takes, and what a hook beneath the mod says of a dialog. */
  writeWaits: number
  /** Milliseconds that each next list of a folder takes. */
  listWaits: number[]
  /** The pane is behind the tab of another one. */
  isBehind: boolean
  /** Milliseconds that the time of day went on, or back, with no timer due: the computer slept, or the clock was set. */
  jump: number
  redraws: number
  beneath: unknown
  /** What the engine and the hooks beneath the mod decide of a call. */
  verdict: unknown
  /** The questions opened in this window, and the answer to each: its text, or a choice among the options. */
  asked: { question: string; options: string[] }[]
  picks: (options: string[]) => string
}

/** As panel.py gives a session: a question to the owner is also in `questions`, with its event. */
export function session(name: string, more: Record<string, unknown> = {}) {
  const asks = (more.asks ?? []) as { group: string; text: string; at: number }[]
  const questions = asks.filter(a => a.group === 'owner' && !a.text.startsWith('a dialog')).map(a => {
    const event = /^([A-Z-]+):/.exec(a.text)?.[1] ?? 'NEEDS-OWNER'
    return { event, label: event, body: a.text, at: a.at }
  })
  return {
    id: name, name, status: 'idle', waitingFor: null, updatedAt: NOW - 60_000, text: 'Done.', textAt: NOW - 60_000, ownerAt: null,
    report: null, error: null, waitsOn: null, partial: false, questions, ...more,
    asks,
  }
}

export const swept = (...sessions: unknown[]) => ({ sessions, detached: [], unreadable: [] })
export const ownDay = (rows: unknown[] = [], unavailable: string[] = []) => ({ rows, unavailable })

export function world(on: On, kind: string, more: Partial<World> = {}) {
  const w: World = {
    who: {
      kind, name: kind === 'coordinator' ? 'coordinator' : 'shop#40', coordinator: 'coordinator (2)', events: EVENTS, todo: false, tags: '',
    },
    whoWaits: 0, sweep: swept(), day: ownDay(), status: { rows: [] }, sweepWaits: 0,
    address: to => ({ to, coordinator: to.startsWith('coordinator') }),
    todo: () => ({ closed: [] }), delivered: true, windowFails: '', attendFails: {}, whoFailures: 0, notices: { items: [], new: [], error: null }, prompts: [], dropsPrompts: false, dropsOwner: false, tagsWaits: 0, kept: null, keeps: [], keepFails: false, keptWaits: [],
    box: '', writes: [], writesFail: false, files: {}, times: {}, writeWaits: 0, listWaits: [], isBehind: false, jump: 0, redraws: 0, beneath: {}, verdict: { decision: 'ask' }, asked: [], picks: o => o[0]!, runs: [], inits: [], sends: [], opens: [], commands: [], tools: [], logs: [], toasts: [],
    ...more,
  }
  // A jump moves the time of day only: no timer comes due by it.
  const jumping = ((event: string, hook: (...a: unknown[]) => unknown) => (on as unknown as (event: string, hook: unknown) => void)(event,
    event === 'clock.now' ? async (...a: unknown[]) => ({ value: ((await hook(...a)) as { value: number }).value + w.jump }) : hook)) as unknown as On
  const clock = mock.clock(jumping, { now: NOW })
  const KEPT = { plugin: 'aidex-coordinator', key: 'kept' } as const
  on('state.get', KEPT, async ($, e, next) => {
    const out = await next(e)
    const waits = w.keptWaits.shift() ?? 0
    if (waits > 0) await clock.sleep(waits)
    return w.kept === null || w.keeps.length > 0 ? out : { value: { value: { shape: 'kept-1', value: w.kept }, version: 0 } } as never
  })
  on('state.set', KEPT, async ($, e, next) => {
    if (w.keepFails) return { deny: 'too long' }
    const out = await next(e)
    w.keeps.push({ value: e.value, lasts: e.lasts })
    return out
  })
  const whole = { isStdoutTruncated: false, isStderrTruncated: false }
  const ok = (value: unknown) => ({ value: { exitCode: 0, stdout: JSON.stringify(value), stderr: '', ...whole } })
  const bad = { value: { exitCode: 1, stdout: '', stderr: 'boom\n', isStdoutTruncated: false, isStderrTruncated: false } }
  on('process.run', async (_, e) => {
    const argv = [...e.argv]
    if (argv[0] === '/bin/sleep') {
      await clock.sleep(Number(argv[1]) * 1000)
      return ok('')
    }
    w.runs.push(argv)
    w.inits.push(e.init ?? {})
    if (w.windowFails && String(argv[2]).endsWith('/window.py')) return { value: { ...bad.value, stderr: w.windowFails + '\n' } }
    if (String(argv[2]).endsWith('/attend.py')) return ok({ opened: [], failed: w.attendFails, locked: false })
    if (String(argv[2]).endsWith('/notice.py')) return w.notices === 'fails' ? bad : ok(w.notices)
    if (argv[0] === 'sh' && w.tagsWaits > 0) await clock.sleep(w.tagsWaits)
    if (!String(argv[2]).endsWith('/panel.py')) return ok('')
    const [verb, ...args] = argv.slice(3)
    if (verb === 'who') {
      if (w.whoWaits > 0) await clock.sleep(w.whoWaits)
      return w.who === 'fails' || w.whoFailures-- > 0 ? bad : ok(w.who)
    }
    if (verb === 'data') {
      if (args[0] === 'sessions') {
        if (w.sweepWaits > 0) await clock.sleep(w.sweepWaits)
        return w.sweep === 'fails' ? bad : ok({ sweep: w.sweep })
      }
      if (args[0] === 'status') return w.status === 'fails' ? bad : ok({ status: w.status })
      return w.day === 'fails' ? bad : ok({ day: w.day })
    }
    if (verb === 'address') return ok(w.address(args[0]!))
    const out = w.todo(args)
    return ok(out)
  })
  on('prompt.read', () => ({ value: { text: w.box, cursor: 0 } }))
  on('fs.write', async (_, e) => {
    if (w.writeWaits > 0) await clock.sleep(w.writeWaits)
    if (w.writesFail) throw new Error('no folder')
    w.writes.push({ path: e.path, text: e.text as string })
    if (e.path.includes('/inbox/')) {
      w.files[e.path] = e.text as string
      delete w.times[e.path]
    }
    return { value: undefined }
  })
  on('fs.read', (_, e) => {
    if (w.files[e.path] === undefined) throw new Error('no such file')
    return { value: w.files[e.path]! } as never
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_, e) => {
    const { questions } = e as unknown as { questions: { question: string; options: { label: string }[] }[] }
    const { question } = questions[0]!
    const options = questions[0]!.options.map(o => o.label)
    w.asked.push({ question, options })
    return { result: { questions, answers: { [question]: w.picks(options) } } } as never
  })
  on('tool.run', { tool: 'Bash' }, () => ({ result: '' }) as never)
  on('tool.check', { tool: 'Bash' }, () => w.verdict as never)
  on('classic.PermissionRequest', () => w.beneath as never)
  on('fs.list', async (_, e) => {
    const waits = w.listWaits.shift() ?? 0
    if (waits > 0) await clock.sleep(waits)
    const names = Object.keys(w.files).filter(p => p.startsWith(`${e.path}/`))
    const now = clock.now() + w.jump
    return { value: names.map(p => ({ name: p.slice(e.path!.length + 1), kind: 'file', size: w.files[p]!.length, mtimeMs: w.times[p] ?? now, isLink: false })) } as never
  })
  on('fs.remove', (_, e) => {
    delete w.files[e.path]
    return { value: undefined } as never
  })
  on('prompt.change', (_, e) => ({ text: e.text }))
  on('prompt.edit', (_, e) => ({ text: e.text.slice(0, e.start) + e.inputText + e.text.slice(e.end), cursor: 0 }))
  on('session.id', () => ({ value: 'me' }))
  on('session.root', () => ({ value: '/work/acme' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('command.run', () => ({ text: 'beneath' }))
  on('session.receive', (_, e) => ({ text: e.text }))
  on('session.send', (_, e) => {
    w.sends.push({ to: e.to, text: e.text })
    return w.delivered ? { isDelivered: true as const } : { isDelivered: false as const, reason: 'gone' }
  })
  on('prompt.submit', (_, e) => {
    if (e.origin.kind === 'plugin') w.prompts.push(e.text)
    return e.text === 'dropped' || (w.dropsOwner && e.origin.kind === 'composer') || (w.dropsPrompts && e.origin.kind === 'plugin') ? { drop: 'blocked' } : { text: e.text }
  })
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.complete', () => ({ text: '' }))
  on('ui.open', (_, e) => {
    w.opens.push({ id: e.id, title: e.title ?? '' })
    return { value: { isPlaced: true as const } }
  })
  on('ui.close', () => ({ value: undefined }))
  const shown = { isShown: true, isFocused: false, isPlaced: true, plugin: 'aidex-coordinator' }
  on('ui.panes', () => ({ value: w.opens.slice(-1).map(p => ({ ...p, ...shown, ...(w.isBehind ? { isShown: false } : {}) })) }))
  on('ui.invalidate', () => {
    w.redraws++
    return { value: undefined }
  })
  on('ui.log', (_, e) => {
    w.logs.push(JSON.stringify(e))
    return { value: undefined }
  })
  on('ui.toast', (_, e) => {
    w.toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  on('command.register', (_, e) => {
    w.commands.push(String(e.name))
    return { value: { command: e.name } }
  })
  on('tool.register', (_, e) => {
    w.tools.push(String(e.name))
    return { value: { tool: `mcp__aidex-coordinator__${e.name}` } }
  })
  return { w, clock }
}

export const start = async ($: Engine, clock: { settle: () => Promise<void> }) => {
  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })
  await clock.settle()
}

export const PANE = {
  plugin: 'aidex-coordinator', surface: 'terminal', component: 'Pane', requestId: 'waiting',
  props: { title: 'Waiting on you', isFocused: false, bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

const mounted = new WeakMap<Engine, { unmount: () => Promise<unknown> }>()

export async function screen($: Engine) {
  await mounted.get($)?.unmount().catch(() => {}) // a test may have done it
  const ui = await $.ui.mount(PANE)
  mounted.set($, ui)
  const text = (await ui.findAll({ type: 'Text' })).map(t => t.text).join('\n')
  const buttons = await ui.findAll({ type: 'Button' })
  return { ui, text, buttons }
}

export const report = (from: string, line: string) => ({
  origin: { kind: 'peer' as const },
  text: 'Another Claude session sent a message:\n' +
    `<cross-session-message from="uds:/x/1.sock" from-name="${from}">\n${line}\n</cross-session-message>`,
})
