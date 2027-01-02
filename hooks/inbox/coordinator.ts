import type { EngineInterface } from 'claude-code'

import type { Asked } from '../../types'
import { draw, newKey, publicOf, sign, wordsOf } from './request'
import type { Given } from './request'

const STALE_MS = 10_000 // a worker writes its request again every two seconds while it waits
const PLACE_MS = 10_000 // an empty place at the end stays this long, so that a new request does not take it at once
const JUMP_MS = 5_000 // between two looks: the computer slept, and the files of the workers look old for a moment
const GONE_MS = 600_000 // a file that nobody took away
const SETTLE_MS = 1_500 // a press sooner after a drawing with other places was meant for what was there before
const HELD_MS = 2_500 // after any press, that no key held down answers twice, or the next request: the first repeat of a key held down comes up to 1.8 s later on macOS
const KEY_MS = 1_000 // a press that comes this soon after an Enter in the pane is that Enter, else a click
const SIGHT_MS = 1_000 // the pane is looked for four times a second: an older look says nothing about now
const MOST = 20
const MOST_OF_ONE = 3
const MOST_BYTES = 64_000

// The private key: only here, in no file and no state. A restart or a new version makes another one.
let key: Uint8Array | null = null
let publicKey = ''
let words = ''
let pressedAt = 0 // the last press, whether it counted or not and whatever was drawn or hidden since
let keyedAt = Number.NEGATIVE_INFINITY // the last Enter in the pane
let aimedAt = '' // the element of the pane that the owner moved the keyboard to last
let signing: { id: string; option: string; isTakenBack: boolean } | null = null // the answer that is on its way
let lookedAt = 0
let awakeAt = 0
let seenAt = 0 // the last look that found the pane in sight; 0 when the last look did not
const over = new Set<string>() // answered or gone: an id never comes back with another text
/** What was chosen for the questions of a dialog and not sent yet, and which screen of it this is: no two screens with other answers have one number. */
type Draft = { given: Given[]; screen: number; fields: Record<string, Field> }
/** The field of a question on one surface: the text in it, which field this is, what it began with, and that it is not drawn now. */
type Field = { text: string; nth: number; held: string | undefined; isAway: boolean }
const FIELD: Field = { text: '', nth: 0, held: undefined, isAway: false }
const drafts = new Map<string, Draft>() // by request
const places = new Map<string, { ids: string[]; layout: string; at: number; drawnAt: number }>() // by surface

export const publicKeyOf = () => publicKey
export const shownWords = () => words
export const givenTo = (id: string): Draft => drafts.get(id) ?? { given: [], screen: 0, fields: {} }
export const fieldOf = (surface: string, id: string) => givenTo(id).fields[surface] ?? FIELD
/** What the field of a question holds on a surface that no Enter kept: nothing is sent from there beside it. */
export function typing(surface: string, id: string, screen: number, text: string) {
  const was = givenTo(id)
  if (screen === was.screen) drafts.set(id, { ...was, fields: { ...was.fields, [surface]: { ...fieldOf(surface, id), text } } })
}
export const isTyping = (surface: string, id: string) => fieldOf(surface, id).text.trim() !== ''
/** A terminal empties a field at each Enter, also one that was refused here, and when the pane goes: another field takes its place, with the words in it. */
export function refill(surface: string, id: string, isAway = false) {
  const was = drafts.get(id)
  const field = fieldOf(surface, id)
  if (was !== undefined && (field.text !== '' || field.held)) drafts.set(id, { ...was, fields: { ...was.fields, [surface]: { text: field.text, nth: field.nth + 1, held: field.text, isAway } } })
}
/** Said at each drawing: a field that was away and comes back is another one, once. */
export function drawnField(surface: string, id: string, isDrawn: boolean) {
  const was = drafts.get(id)
  const field = fieldOf(surface, id)
  if (!isDrawn && !field.isAway) refill(surface, id, true)
  else if (isDrawn && field.isAway && was !== undefined) drafts.set(id, { ...was, fields: { ...was.fields, [surface]: { ...field, held: field.text, isAway: false } } })
}

export async function begin() {
  key = newKey()
  publicKey = await publicOf(key)
  words = await wordsOf(publicKey)
}

/** Where the workers read the public key. Only the coordinator that they report to writes it: after a handoff the one before is still up. */
export async function show($: EngineInterface, folder: string) {
  if (key === null || (await $.fs.read(`${folder}/public`).catch(() => '')) === publicKey) return
  await $.fs.write(`${folder}/public`, publicKey)
}

const isOurs = (f: { kind: string; name: string }) => f.kind === 'file' && /^[0-9a-f]{32}\.json$/.test(f.name)
const headOf = (raw: string) => JSON.parse(raw) as { id: string; session: string }

/** What is over goes after a while; above one that still waits in a place on the screen it keeps its own, so that no request ever moves
 *  under the pointer. Nothing else takes a place away, not even a list that is full. */
function trimmed(all: Asked[], now: number): Asked[] {
  const shown = new Set([...places.values()].flatMap(p => p.ids))
  const last = all.findLastIndex(a => (a.end === '' ? shown.has(headOf(a.raw).id) : now - a.endedAt < PLACE_MS))
  return all.filter((a, i) => i <= last || a.end === '')
}

/** The requests, each as it was first read, in the order they came; `before` itself when nothing changed. */
export async function look($: EngineInterface, folder: string, before: Asked[]): Promise<Asked[]> {
  if (key === null) return before
  const now = await $.clock.now()
  if (now - lookedAt > JUMP_MS) awakeAt = now
  lookedAt = now
  const listed = await $.fs.list(`${folder}/asks`).catch(() => null)
  if (listed === null && before.length > 0) return before
  const files = (listed ?? []).filter(isOurs)
  const isJudged = now - awakeAt >= JUMP_MS
  const old = files.filter(f => Math.abs(now - f.mtimeMs) > GONE_MS).map(f => `asks/${f.name}`)
  for (const f of (await $.fs.list(`${folder}/answers`).catch(() => [])).filter(isOurs)) if (Math.abs(now - f.mtimeMs) > GONE_MS) old.push(`answers/${f.name}`)
  if (isJudged) for (const name of old) await $.fs.remove(`${folder}/${name}`).catch(() => {})
  const here = new Set(files.map(f => f.name.slice(0, 32)))
  const waiting = files.filter(f => f.size <= MOST_BYTES && Math.abs(now - f.mtimeMs) < STALE_MS).sort((a, b) => a.mtimeMs - b.mtimeMs).map(f => f.name.slice(0, 32))
  let all = before.map(a => {
    const { id } = headOf(a.raw)
    if (a.end !== '' || waiting.includes(id) || (!isJudged && here.has(id))) return a
    over.add(id)
    return { ...a, end: 'Withdrawn, or answered in its window.', endedAt: now }
  })
  const known = new Set(all.map(a => headOf(a.raw).id))
  for (const id of waiting) {
    if (known.has(id) || over.has(id)) continue
    if (all.length >= MOST) break
    const raw = await $.fs.read(`${folder}/asks/${id}.json`).catch(() => '')
    if (draw(raw, publicKey, 80, MOST)?.id !== id) continue
    const { session } = headOf(raw)
    if (all.filter(a => a.end === '' && headOf(a.raw).session === session).length < MOST_OF_ONE) all.push({ raw, end: '', endedAt: 0 })
  }
  all = trimmed(all, now)
  for (const id of drafts.keys()) if (!all.some(a => headOf(a.raw).id === id)) drafts.delete(id)
  return all.length === before.length && all.every((a, i) => a.raw === before[i]!.raw && a.end === before[i]!.end) ? before : all
}

/** The list that was looked up, with what was pressed meanwhile: an answer is never undone. */
export const merged = (looked: Asked[], now: Asked[]) => looked.map(a => now.find(n => n.raw === a.raw && n.end !== '') ?? a)

/** Each drawing says what is in which place. The lock of a press starts anew when that changed. A terminal that was away is known by the looks at
 *  the pane (`sighted`); of another screen nothing tells, so there it starts anew too when it was not drawn for as long as the lock lasts. Any other
 *  drawing keeps the start, else a board that is drawn anew would refuse who has read it for long. */
export function placed(surface: string, ids: string[], layout: string, now: number) {
  const was = places.get(surface)
  const isKept = was?.layout === layout && now >= was.drawnAt && (surface === 'terminal' || now - was.drawnAt < SETTLE_MS)
  places.set(surface, { ids, layout, at: isKept ? was.at : now, drawnAt: now })
}

/** The pane is not in sight any more: what was in which place was read by nobody since, so a press waits for the next drawing. */
export function forget() {
  places.clear()
  for (const [id, { fields }] of drafts) for (const surface of Object.keys(fields)) drawnField(surface, id, false)
}

const isSeen = (now: number) => seenAt > 0 && now >= seenAt && now - seenAt <= SIGHT_MS

/** One look at where the pane is. True: it is back, or nobody looked for a while (a sleep, another time of day), so it has to be drawn anew. */
export function sighted(isShown: boolean, now: number): boolean {
  const isSame = isShown ? isSeen(now) : seenAt === 0
  seenAt = isShown ? now : 0
  if (!isSame) forget()
  return isShown && !isSame
}

/** A press of anything else that is drawn. A key held down on it may come to a button of a request when the focus moves. */
export const pressedElsewhere = (now: number) => void (pressedAt = now)

/** The owner moved the keyboard to this element of the pane. When what has the keyboard goes, the engine hands it to what took its place and says
 *  nothing, so an Enter meant for one button would fall on another, maybe the Yes of another request: see `counted`. */
export const aimed = (element = '') => void (aimedAt = element)
/** An Enter in the pane; no time: it was heard, and the clock is being read. */
export const keyed = (now = Number.POSITIVE_INFINITY) => void (keyedAt = now)

/** Where the owner must have gone with the keyboard for a press to count. `heard`: only an Enter that was heard asks for it, its very button.
 *  With the keyboard in the pane any press may be an Enter that was not heard: `element` asks for the button, `request` for anything of its request. */
export type Aim = 'heard' | 'request' | 'element'

/** Every press on a request passes here. The start of the lock of its place when it counts; null when the places had just changed, a key is held down,
 *  another answer is on its way, this one is over, or it is an Enter on a button (`element`) that the owner had not moved the keyboard to. A press that would answer `option` on a request whose other answer is on its way takes that back. */
function counted(surface: string, id: string, option: string | null, element: string | null, aim: Aim, now: number): number | null {
  const place = places.get(surface)
  const isHeld = now >= pressedAt && now - pressedAt < HELD_MS
  const isKey = aim === 'element' || keyedAt === Number.POSITIVE_INFINITY || (now >= keyedAt && now - keyedAt < KEY_MS)
  const isAstray = element !== null && ((isKey && aimedAt !== element) || (aim === 'request' && !aimedAt.startsWith(`inbox:${id}:`)))
  pressedAt = now
  if (signing !== null) {
    if (signing.id === id && signing.option !== option) signing.isTakenBack = true
    return null
  }
  return isHeld || isAstray || key === null || over.has(id) || place === undefined || !isSeen(now) || now < place.at || now - place.at < SETTLE_MS ? null : place.at
}

/** Keeps what was chosen for the next question of a dialog, or takes the last one away (`back`). Nothing leaves this process, and the pane draws
 *  all of it before it can be sent. `nothing`: no choice of it can be kept, but it is a press like any other, for a key held down and for an
 *  answer on its way. `before`: what the pane showed when it was pressed; `element`: the button, null for the field. */
export async function give($: EngineInterface, surface: string, id: string, before: Given[], next: Given | 'back' | 'nothing', element: string | null = null, aim: Aim = 'heard'): Promise<'kept' | 'early' | 'nothing'> {
  const isCounted = counted(surface, id, null, element, aim, await $.clock.now()) !== null
  const { given, screen } = givenTo(id)
  if (!isCounted || JSON.stringify(given) !== JSON.stringify(before)) return 'early'
  if (next === 'nothing') return 'nothing'
  drafts.set(id, { given: next === 'back' ? before.slice(0, -1) : [...before, next], screen: screen + 1, fields: {} })
  return 'kept'
}

/** Signs the text that was drawn over the button. `early`: the press did not count (`counted`).
 *  Another button of the same request takes back an answer that is still on its way, from any screen.
 *  `before`: the choices that this screen showed. `off`: the switch is off by now. */
export async function answer($: EngineInterface, folder: string, surface: string, id: string, raw: string, option: string, before: Given[], element: string, aim: Aim, isOn: () => Promise<boolean>): Promise<'sent' | 'early' | 'off'> {
  const at = counted(surface, id, option, element, aim, await $.clock.now())
  if (at === null || key === null || JSON.stringify(givenTo(id).given) !== JSON.stringify(before)) return 'early'
  const mine = { id, option, isTakenBack: false }
  signing = mine
  try {
    if (!(await isOn())) return 'off'
    if (mine.isTakenBack || places.get(surface)?.at !== at || over.has(id)) return 'early'
    over.add(id)
    await $.fs.write(`${folder}/answers/${id}.json`, JSON.stringify({ answer: option, mark: await sign(key, raw, option) }))
    return 'sent'
  } catch (error) {
    over.delete(id)
    throw error
  } finally {
    signing = null
  }
}
