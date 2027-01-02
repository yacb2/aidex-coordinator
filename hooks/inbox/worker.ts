import type { EngineInterface } from 'claude-code'

import { NO, YES, answersIn, isSigned, isTaken, newId, newKey, publicOf, questionsOf, rawOf, unhex, wordsOf } from './request'

const POLL_S = '0.4'
const BEATS = 5 // polls between two signs that this session still waits
const MOST_WHY = 400
const MOST_REASONS = 20
const UNKNOWN = 'not known, look at the dialog in its window'
const NONE = 'None of these'
const QUESTION =
  'To answer this session from the coordinator: which five words are after "This coordinator:", the first line of the pane in the coordinator\'s window? Scroll it to its top and look only at that line. One letter that differs means none of these.'

// The key whose answers count. Only here: a restart or a reload asks for the words again.
let trusted = ''
let isPairDue = false
let isConnecting = false

/** A dialog that is open here. The engine cuts the wait of one that was refused in this window, not of one that was allowed. */
export type Wait = { tool: string; agent: string; input: Record<string, unknown>; isOver: boolean }
const waits = new Set<Wait>()
let left: string[] = [] // files of a wait that was cut: nothing can be removed then

type Asked = { session_id: string; cwd: string; tool_name: string; tool_input: unknown; agent_id?: string; agent_type?: string }
type Decision = { behavior: 'allow'; updatedInput?: Record<string, unknown> } | { behavior: 'deny'; message: string; interrupt: true }

async function publicKey($: EngineInterface, folder: string): Promise<string> {
  const text = (await $.fs.read(`${folder}/public`).catch(() => '')).trim()
  return unhex(text).length === 32 ? text : ''
}

/** Before anything else is awaited: the dialog may be over by then. */
export function begun(e: Asked): Wait {
  const input = e.tool_input !== null && typeof e.tool_input === 'object' ? (e.tool_input as Record<string, unknown>) : {}
  const wait = { tool: e.tool_name, agent: e.agent_id ?? '', input, isOver: false }
  waits.add(wait)
  return wait
}
export const ended = (wait: Wait) => void waits.delete(wait)

/** The owner's signed answer to this dialog, or null when it ended in the worker's own window, which stays usable all the time. */
export async function waitForAnswer($: EngineInterface, e: Asked, name: string, folder: string, signal: AbortSignal, wait: Wait): Promise<Decision | null> {
  const { input } = wait
  if (!isTaken(e.tool_name, input) || isConnecting) return null
  const shown = await publicKey($, folder)
  if (shown === '') return null // no coordinator with an inbox is up
  if (trusted !== shown) isPairDue = true
  const key = trusted
  const id = newId()
  const raw = rawOf({ id, session: e.session_id, name, agent: e.agent_id ? e.agent_type || 'yes' : '', why: whyOf(e), folder: e.cwd, key, tool: e.tool_name, input })
  const ask = `${folder}/asks/${id}.json`
  const answer = `${folder}/answers/${id}.json`
  try {
    for (let n = 0; !signal.aborted && !wait.isOver; n++) {
      if (n % BEATS === 0) await $.fs.write(ask, raw)
      await $.process.run(['/bin/sleep', POLL_S], { timeoutMs: 5000 })
      if (key === '') continue
      let got: { answer?: unknown; mark?: unknown } | null
      try {
        got = JSON.parse(await $.fs.read(answer))
      } catch {
        continue
      }
      if (typeof got?.answer !== 'string' || typeof got.mark !== 'string' || !(await isSigned(key, raw, got.answer, got.mark))) continue
      if (signal.aborted || wait.isOver) return null
      return decided(e.tool_name, input, got.answer)
    }
    return null
  } catch (error) {
    if (signal.aborted) return null // answered in this window: the wait was cut
    throw error
  } finally {
    if (signal.aborted) left.push(ask, answer)
    else for (const file of [ask, answer]) await $.fs.remove(file).catch(() => {})
  }
}

/** Why a hook wants the owner to be asked about a call; empty when it is the engine that asks. The engine tells it before it opens the dialog. */
const reasons = new Map<string, string>()
const callOf = (tool: string, agent: string, input: unknown) => JSON.stringify([agent, tool, input])
export function checked(tool: string, agent: string, input: unknown, out: { decision: string; reason?: string; hook?: string; plugin?: string }) {
  const call = callOf(tool, agent, input)
  reasons.delete(call) // the last check of a call is the one that its dialog comes from
  if (out.decision !== 'ask') return
  const reason = out.reason || 'it gave no reason'
  const why = out.plugin ? `plugin ${out.plugin}: ${reason}` : out.hook ? reason : ''
  reasons.set(call, why.length > MOST_WHY ? `${why.slice(0, MOST_WHY)} [cut]` : why)
  if (reasons.size > MOST_REASONS) reasons.delete(reasons.keys().next().value!)
}
const whyOf = (e: Asked) => reasons.get(callOf(e.tool_name, e.agent_id ?? '', e.tool_input)) ?? UNKNOWN

/** This call was allowed, so its dialog is over, whoever allowed it. */
export function allowed(tool: string, agent: string, e: Record<string, unknown>) {
  for (const w of waits) {
    const isIt = tool === 'AskUserQuestion' || Object.entries(w.input).every(([k, v]) => JSON.stringify(v) === JSON.stringify(e[k]))
    if (w.tool === tool && w.agent === agent && isIt) {
      w.isOver = true
      return
    }
  }
}

/** The turn is over, and with it every dialog of it. */
export async function endWaits($: EngineInterface, agent: string) {
  for (const w of waits) if (w.agent === agent) w.isOver = true
  for (const call of reasons.keys()) if (JSON.parse(call)[0] === agent) reasons.delete(call)
  const files = left
  left = []
  for (const file of files) await $.fs.remove(file).catch(() => {})
}

function decided(tool: string, input: Record<string, unknown>, answer: string): Decision | null {
  const all = questionsOf(tool, input)
  if (all) {
    const answers = answersIn(all, answer)
    return answers && { behavior: 'allow', updatedInput: { questions: input.questions, answers } }
  }
  if (answer === YES) return { behavior: 'allow' }
  // As a No in its window: the turn stops, so nothing that was to come after this call goes on by itself.
  return answer === NO ? { behavior: 'deny', message: 'The owner said No in the coordinator.', interrupt: true } : null
}

/** After a turn that needed the owner, in this window: which words the coordinator's pane shows, among others that no pane shows. */
export async function connect($: EngineInterface, folder: string, isFree: () => boolean, isOn: () => Promise<boolean>) {
  if (!isPairDue || isConnecting) return
  const key = await publicKey($, folder)
  if (key === '' || key === trusted) {
    isPairDue = false
    return
  }
  if (!(await isOn())) return
  const real = await wordsOf(key)
  const others = await Promise.all([0, 1].map(async () => wordsOf(await publicOf(newKey()))))
  const at = crypto.getRandomValues(new Uint8Array(1))[0]! % 3 // 256 is not a multiple of 3: of no weight here, the place is no secret
  const [a, b] = others as [string, string]
  // The first option is the one that a key typed for something else would choose.
  const options = [NONE, ...(at === 0 ? [real, a, b] : at === 1 ? [a, real, b] : [a, b, real])]
  if (!isFree() || waits.size > 0) return // a subagent may have a dialog open, or another turn began: after that one
  isPairDue = false
  isConnecting = true
  try {
    const got = await $.ui.ask(QUESTION, { options })
    if (got === real) trusted = key
  } catch {
    // closed with no answer: not connected
  } finally {
    isConnecting = false
  }
}
