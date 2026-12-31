import * as ed from './noble-ed25519/index.js'

/** What a worker waits for. The text of this object, `raw`, is what the pane draws and what the coordinator signs. */
export type Request = { id: string; session: string; name: string; agent: string; why: string; folder: string; key: string; tool: string; input: Record<string, unknown> }
/** A request as the pane draws it. No `options`: it cannot be shown whole, or its worker does not trust this coordinator. */
export type Drawn = { id: string; raw: string; session: string; key: string; title: string; lines: string[]; options: string[] }

export const NO = 'No'
export const YES = 'Yes, this once'
const FIELDS = ['id', 'session', 'name', 'agent', 'why', 'folder', 'key', 'tool', 'input']
const LONGEST_LABEL = 40
// Each try at a key with words that look like others costs a digest of this many bytes, this many times.
const ROUNDS = 32
const BLOCK = 1 << 20

export const hex = (b: Uint8Array) => [...b].map(x => x.toString(16).padStart(2, '0')).join('')
export const unhex = (s: string) => (/^([0-9a-f]{2})+$/.test(s) ? Uint8Array.from(s.match(/../g)!, x => parseInt(x, 16)) : new Uint8Array())
export const newId = () => hex(crypto.getRandomValues(new Uint8Array(16)))
export const newKey = () => ed.utils.randomSecretKey()
export const publicOf = async (key: Uint8Array) => hex(await ed.getPublicKeyAsync(key))

const signedText = (raw: string, answer: string) => new TextEncoder().encode(JSON.stringify(['aidex-coordinator inbox', raw, answer]))
export const sign = async (key: Uint8Array, raw: string, answer: string) => hex(await ed.signAsync(signedText(raw, answer), key))
export async function isSigned(publicKey: string, raw: string, answer: string, mark: string): Promise<boolean> {
  const k = unhex(publicKey)
  const m = unhex(mark)
  if (k.length !== 32 || m.length !== 64) return false
  return ed.verifyAsync(m, signedText(raw, answer), k, { zip215: false }).catch(() => false)
}

/** Five words that can be said aloud, made from the public key itself: about 63 bits. */
export async function wordsOf(publicKey: string): Promise<string> {
  const block = new Uint8Array(BLOCK)
  block.set(new TextEncoder().encode(`words ${publicKey}`))
  let h = new Uint8Array()
  for (let i = 0; i < ROUNDS; i++) {
    h = new Uint8Array(await crypto.subtle.digest('SHA-512', block))
    block.set(h) // at its beginning, so that no try can keep a part of the work of another
  }
  let n = h.reduce((r, x) => (r << 8n) | BigInt(x), 0n)
  const take = (s: string) => {
    const c = s[Number(n % BigInt(s.length))]!
    n /= BigInt(s.length)
    return c
  }
  const half = () => take('bcdfghjklmnprstv') + take('aeiou')
  return Array.from({ length: 5 }, () => half() + half()).join(' ')
}

/** What is not plain to the eye is written out between marks that no text can hold, for they would be written out too. */
export const plain = (s: string) => [...s].map(c => ((c >= ' ' && c <= '~') || 'áéíóúñüÁÉÍÓÚÑÜ¿¡'.includes(c) ? c : `‹${c.codePointAt(0)!.toString(16)}›`)).join('')

/** `!` begins the reason of a hook, `|` a field, `+` a line break inside it, `:` the rest of a line too long for the pane: no value can pass for another field. */
function rows(field: string, width: number, breaks = true): string[] {
  const cut = new RegExp(`.{1,${Math.max(8, width - 2)}}`, 'g')
  return (breaks ? field.split('\n') : [field]).flatMap((l, n) => (plain(l).match(cut) ?? ['']).map((x, i) => `${i ? ':' : n ? '+' : '|'} ${x}`))
}

type Question = { question: string; header?: string; options: { label: string; description?: string }[] }
const hasOnly = (o: object, keys: string[]) => Object.keys(o).every(k => keys.includes(k))
/** The one question of an AskUserQuestion that can be answered by one button, or null. The worker and the pane both ask here. */
export function questionOf(tool: string, input: Record<string, unknown>): Question | null {
  const all = tool === 'AskUserQuestion' ? input.questions : null
  if (!Array.isArray(all) || all.length !== 1 || !hasOnly(input, ['questions'])) return null
  const q = all[0] as Partial<Question> & { multiSelect?: unknown }
  if (typeof q?.question !== 'string' || !hasOnly(q, ['question', 'header', 'multiSelect', 'options']) || !['string', 'undefined'].includes(typeof q.header) || q.multiSelect || !Array.isArray(q.options) || q.options.length === 0) return null
  const labels = q.options.map(o => o?.label)
  if (labels.some(l => typeof l !== 'string' || !l || l !== l.trim()) || new Set(labels.map(l => (l as string).toLowerCase())).size < labels.length) return null
  return q.options.every(o => hasOnly(o, ['label', 'description']) && ['string', 'undefined'].includes(typeof o.description)) ? (q as Question) : null
}
/** Whether the inbox takes it at all; else its dialog stays in the worker's window. */
export const isTaken = (tool: string, input: Record<string, unknown>) =>
  tool !== 'ExitPlanMode' && (tool !== 'AskUserQuestion' || questionOf(tool, input) !== null) // a plan is not in the input

export const rawOf = (r: Request) => JSON.stringify(FIELDS.reduce((o, f) => ({ ...o, [f]: r[f as keyof Request] }), {}))

/** Everything here comes from `raw`, or null when it is no request. `publicKey`: that of this coordinator. */
export function draw(raw: string, publicKey: string, width: number, rowsLeft: number): Drawn | null {
  let r: Request
  try {
    r = JSON.parse(raw)
    // Written back it has to be the same text: a key given twice, or a number written in another way, would be drawn as one thing and read as another.
    if (r === null || typeof r !== 'object' || Object.keys(r).join() !== FIELDS.join() || JSON.stringify(r) !== raw) return null
  } catch {
    return null
  }
  if (!/^[0-9a-f]{32}$/.test(r.id) || !/^[0-9a-f-]{36}$/.test(r.session) || !/^([0-9a-f]{64})?$/.test(r.key)) return null
  if (typeof r.name !== 'string' || typeof r.agent !== 'string' || typeof r.why !== 'string' || typeof r.folder !== 'string' || typeof r.tool !== 'string' || !r.input || typeof r.input !== 'object' || Array.isArray(r.input)) return null
  if (!isTaken(r.tool, r.input)) return null
  if (!Object.keys(r.input).every(k => /^(?!.*hook)[\w.-]+$/i.test(k))) return null // the name of a field may be the caller's: none looks like `why a hook asks`
  const q = questionOf(r.tool, r.input)
  const body = q
    ? [...(q.header ? [`header: ${q.header}`] : []), `question: ${q.question}`, ...q.options.map(o => `- ${o.label}: ${o.description ?? ''}`)]
    : Object.entries(r.input).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
  const head = [`from: ${r.name} (${r.session.slice(0, 8)})`, ...(r.agent ? [`subagent: ${r.agent}`] : []), `folder: ${r.folder}`, `tool: ${r.tool}`]
  const lines = [...head.flatMap(f => rows(f, width, false)), ...(r.why ? rows(`why a hook asks: ${r.why}`, width).map((l, i) => (i ? l : l.replace('|', '!'))) : []), ...body.flatMap(f => rows(f, width))]
  const labels = q ? q.options.map(o => o.label) : [NO, YES]
  const isWhole = lines.length + 1 <= rowsLeft && labels.every(l => plain(l) === l && l.length <= LONGEST_LABEL) && labels.reduce((n, l) => n + l.length + 5, 0) <= width
  const title = `${plain(r.name).slice(0, 40)} (${r.session.slice(0, 8)})`
  return { id: r.id, raw, session: r.session, key: r.key, title, lines, options: isWhole && r.key === publicKey ? labels : [] }
}
