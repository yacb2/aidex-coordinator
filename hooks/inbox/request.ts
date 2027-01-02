import * as ed from './noble-ed25519/index.js'

/** What a worker waits for. The text of this object, `raw`, is what the pane draws and what the coordinator signs. */
export type Request = { id: string; session: string; name: string; agent: string; why: string; folder: string; key: string; tool: string; input: Record<string, unknown> }
/** What the owner chose for one question: one of its options, or words of his own. */
export type Given = { pick: string } | { words: string }
/** `send` is the answer that the press signs; `give` keeps a choice here and sends nothing; `back` takes the last one away. `said` tells what was sent. */
export type Choice = { label: string; send: string; said: string } | { label: string; give: Given } | { label: string; back: true }
/** A request as the pane draws it, `height` rows with the empty one under it. No `choices`: it cannot be shown whole, or its worker does not trust this coordinator. */
export type Drawn = { id: string; raw: string; session: string; key: string; title: string; lines: string[]; choices: Choice[]; isRow: boolean; takesWords: boolean; height: number }

export const NO = 'No'
export const YES = 'Yes, this once'
const FIELDS = ['id', 'session', 'name', 'agent', 'why', 'folder', 'key', 'tool', 'input']
const MOST_QUESTIONS = 4
const MOST_WORDS = 2000
export const WORDS_ROWS = 2 // the field for them keeps these, whatever it holds: it never pushes what stands below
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
function isQuestion(x: unknown): x is Question {
  const q = x as Partial<Question> & { multiSelect?: unknown }
  if (typeof q?.question !== 'string' || !hasOnly(q, ['question', 'header', 'multiSelect', 'options']) || !['string', 'undefined'].includes(typeof q.header) || q.multiSelect || !Array.isArray(q.options) || q.options.length === 0) return false
  const labels = q.options.map(o => o?.label)
  if (labels.some(l => typeof l !== 'string' || !l || l !== l.trim()) || new Set(labels.map(l => (l as string).toLowerCase())).size < labels.length) return false
  return q.options.every(o => hasOnly(o, ['label', 'description']) && ['string', 'undefined'].includes(typeof o.description))
}
/** The questions of an AskUserQuestion when each can be answered by one option or by words, or null. The worker and the pane both ask here. */
export function questionsOf(tool: string, input: Record<string, unknown>): Question[] | null {
  const all = tool === 'AskUserQuestion' ? input.questions : null
  if (!Array.isArray(all) || all.length === 0 || all.length > MOST_QUESTIONS || !hasOnly(input, ['questions']) || !all.every(isQuestion)) return null
  return new Set(all.map(q => q.question)).size === all.length ? all : null // an answer is kept under the text of its question
}
export const isWords = (s: unknown): s is string => typeof s === 'string' && s !== '' && s === s.trim() && s.length <= MOST_WORDS

/** All the answers of a dialog as one text, each in the place of its question. */
export const answerOf = (given: Given[]) => JSON.stringify(given)
/** That text read back for these very questions, or null when it is not one answer to each. */
export function answersIn(questions: Question[], answer: string): Record<string, string> | null {
  let given: unknown
  try {
    given = JSON.parse(answer)
  } catch {
    return null
  }
  if (!Array.isArray(given) || given.length !== questions.length || JSON.stringify(given) !== answer) return null
  const out: [string, string][] = []
  for (const [i, g] of given.entries()) {
    if (g === null || typeof g !== 'object' || Object.keys(g).length !== 1) return null
    const q = questions[i]!
    if (isWords(g.words)) out.push([q.question, g.words])
    else if (q.options.some(o => o.label === g.pick)) out.push([q.question, g.pick])
    else return null
  }
  return Object.fromEntries(out)
}
/** Whether the inbox takes it at all; else its dialog stays in the worker's window. */
export const isTaken = (tool: string, input: Record<string, unknown>) =>
  tool !== 'ExitPlanMode' && (tool !== 'AskUserQuestion' || questionsOf(tool, input) !== null) // a plan is not in the input

export const rawOf = (r: Request) => JSON.stringify(FIELDS.reduce((o, f) => ({ ...o, [f]: r[f as keyof Request] }), {}))

/** One question at a time, then all the answers together with what sends them. One question alone is sent by the press of its option. */
function asking(all: Question[], given: Given[]): { body: string[]; choices: Choice[]; takesWords: boolean } {
  const back: Choice[] = given.length > 0 ? [{ label: 'Back', back: true }] : []
  const of = (i: number) => (all.length === 1 ? '' : ` ${i + 1} of ${all.length}`)
  const q = all[given.length]
  if (q === undefined) {
    const label = all.length === 1 ? 'Send this answer' : `Send these ${all.length} answers`
    const body = all.flatMap((x, i) => {
      const g = given[i]!
      return [`question${of(i)}: ${x.question}`, 'pick' in g ? `YOUR ANSWER: ${g.pick}` : `YOUR WORDS: ${g.words}`]
    })
    return { body, choices: [{ label, send: answerOf(given), said: all.length === 1 ? 'your words' : `${all.length} answers` }, ...back], takesWords: false }
  }
  const body = [...(q.header ? [`header: ${q.header}`] : []), `question${of(given.length)}: ${q.question}`, ...q.options.map(o => `- ${o.label}: ${o.description ?? ''}`)]
  const picks = q.options.map((o): Choice => (all.length === 1 ? { label: o.label, send: answerOf([{ pick: o.label }]), said: o.label } : { label: o.label, give: { pick: o.label } }))
  return { body, choices: [...picks, ...back], takesWords: true }
}

/** Everything here comes from `raw`, and from what the owner chose so far, or null when it is no request. `publicKey`: that of this coordinator. */
export function draw(raw: string, publicKey: string, width: number, rowsLeft: number, given: Given[] = []): Drawn | null {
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
  const all = questionsOf(r.tool, r.input)
  if (given.length > (all?.length ?? 0)) return null
  const q = all && asking(all, given)
  const body = q ? q.body : Object.entries(r.input).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
  const head = [`from: ${r.name} (${r.session.slice(0, 8)})`, ...(r.agent ? [`subagent: ${r.agent}`] : []), `folder: ${r.folder}`, `tool: ${r.tool}`]
  const lines = [...head.flatMap(f => rows(f, width, false)), ...(r.why ? rows(`why a hook asks: ${r.why}`, width).map((l, i) => (i ? l : l.replace('|', '!'))) : []), ...body.flatMap(f => rows(f, width))]
  const choices: Choice[] = q ? q.choices : [NO, YES].map(label => ({ label, send: label, said: label }))
  const takesWords = q?.takesWords ?? false
  // An option of a question has a row of its own: its label is as long as its writer wanted.
  const controls = (q ? choices.length : 1) + (takesWords ? WORDS_ROWS : 0)
  // Every screen that comes after has to be possible here too, or what was chosen could not be sent: with the longest option where none was chosen yet.
  const next = all && all.length > 1 ? all[given.length] : undefined
  const isSendable = next === undefined || draw(raw, publicKey, width, rowsLeft, [...given, { pick: next.options.map(o => o.label).reduce((m, l) => (l.length > m.length ? l : m)) }])?.choices.length !== 0
  const isWhole = isSendable && lines.length + controls <= rowsLeft && (q ? choices.every(c => plain(c.label) === c.label && c.label.length + 6 <= width) : NO.length + YES.length + 10 <= width)
  const title = `${plain(r.name).slice(0, 40)} (${r.session.slice(0, 8)})`
  const isOpen = isWhole && r.key === publicKey
  return { id: r.id, raw, session: r.session, key: r.key, title, lines, choices: isOpen ? choices : [], isRow: q === null, takesWords: isOpen && takesWords, height: lines.length + controls + 1 }
}

/** What a press is meant for: two screens of one shape with another text are two, or the lock would not start anew between them. */
export const sightOf = (d: Pick<Drawn, 'id' | 'lines' | 'choices'>) => [d.id, d.lines, d.choices.map(c => c.label)]
