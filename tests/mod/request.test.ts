import { expect, test } from 'claude-code/testing'
import { draw, isSigned, newId, newKey, plain, publicOf, questionOf, rawOf, sign, wordsOf, YES } from '../../hooks/inbox/request'

const KEY = 'ab'.repeat(32)
const request = (input: Record<string, unknown>, more = {}) =>
  rawOf({ id: 'a'.repeat(32), session: '11111111-2222-4333-8444-555555555555', name: 'AC-1', agent: '', why: '', folder: '/w', key: KEY, tool: 'Bash', input, ...more })
const drawn = (raw: string, width = 74, rows = 20) => draw(raw, KEY, width, rows)
const ask = (q: object) => ({ tool: 'AskUserQuestion', input: { questions: [{ question: 'Which?', options: [{ label: 'A' }, { label: 'B' }], ...q }] } })

test('the signer agrees with the vector 2 of RFC 8032', async () => {
  const k = Uint8Array.from('4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb'.match(/../g)!, x => parseInt(x, 16))
  expect(await publicOf(k)).toBe('3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c')
})

test('an answer counts for its request, its text and its key only', async () => {
  const k = newKey(), pub = await publicOf(k), raw = request({ command: 'ls' }), mark = await sign(k, raw, YES)
  expect(await isSigned(pub, raw, YES, mark)).toBe(true)
  expect(await isSigned(pub, request({ command: 'ls ' }), YES, mark)).toBe(false)
  expect(await isSigned(pub, raw, 'No', mark)).toBe(false)
  expect(await isSigned(await publicOf(newKey()), raw, YES, mark)).toBe(false)
  for (const bad of ['', mark.slice(2), `${mark}00`, mark.toUpperCase(), 'zz'.repeat(64)]) expect(await isSigned(pub, raw, YES, bad)).toBe(false)
})

test('a public key that would sign anything is refused', async () => {
  const mark = `01${'00'.repeat(63)}`
  for (const weak of ['00'.repeat(32), `01${'00'.repeat(31)}`, `ec${'ff'.repeat(30)}7f`]) expect(await isSigned(weak, 'x', YES, mark)).toBe(false)
})

test('the words come from the key, and ids do not repeat', async () => {
  expect(await wordsOf(KEY)).toBe(await wordsOf(KEY))
  expect(await wordsOf(KEY)).toMatch(/^([a-z]{4} ){4}[a-z]{4}$/)
  expect(await wordsOf('cd'.repeat(32))).not.toBe(await wordsOf(KEY))
  expect(newId()).not.toBe(newId())
})

test('every field is drawn, and nothing in a value passes for another field', () => {
  const d = drawn(request({ command: 'rm x', description: 'a\ncommand: ls', dangerouslyDisableSandbox: true }))!
  expect(d.lines).toEqual(['| from: AC-1 (11111111)', '| folder: /w', '| tool: Bash', '| command: rm x', '| description: a', '+ command: ls', '| dangerouslyDisableSandbox: true'])
  expect(d.options).toEqual(['No', YES])
})

test('odd characters are written out', () => {
  expect(plain('a\u202eb\u001b[2Jс‹')).toBe('a‹202e›b‹1b›[2J‹441›‹2039›')
  expect(drawn(request({}, { name: 'x\nThis coordinator: a' }))!.lines[0]).toBe('| from: x‹a›This coordinator: a (11111111)')
})

test('what does not fit whole has no buttons', () => {
  const raw = request({ command: `ls ${' '.repeat(300)}rm` })
  expect(drawn(raw)!.options).toHaveLength(2)
  expect(drawn(raw, 74, 8)!.options).toEqual([])
  expect(drawn(raw, 20)!.options).toEqual([])
  expect(drawn(request({ command: 'ls' }), 74, 5)!.options).toHaveLength(2)
  expect(drawn(request({ command: 'ls' }), 74, 4)!.options).toEqual([])
})

test('a worker that trusts another key, or none, has no buttons', () => {
  for (const key of ['', 'cd'.repeat(32)]) expect(drawn(request({ command: 'ls' }, { key }))!.options).toEqual([])
})

test('a question shows its options, and one of another shape is not taken', () => {
  const d = drawn(request({}, ask({})))!
  expect(d.options).toEqual(['A', 'B'])
  expect(d.lines).toContain('| question: Which?')
  for (const q of [{ multiSelect: true }, { more: 1 }, { header: 3 }, { options: [{ label: 'A', preview: 'x' }] }, { options: [{ label: 'Yes' }, { label: 'yes' }] }, { options: [{ label: 'Yes' }, { label: 'Yes ' }] }, { options: [] }, { options: [{ label: 'A' }, { label: 'A' }] }, { question: 3 }, { options: [{}] }]) expect(drawn(request({}, ask(q)))).toBe(null)
  expect(questionOf('AskUserQuestion', {})).toBe(null)
  expect(questionOf('Bash', { questions: [{ question: 'x', options: [{ label: 'Yes' }] }] })).toBe(null)
  expect(drawn(request({}, ask({ options: [{ label: 'A\u202e' }, { label: 'B' }] })))!.options).toEqual([])
})

test('what is no request is not drawn', () => {
  const raw = request({ command: 'ls' })
  const bad = ['', '{', 'null', '[]', `${raw} `, raw.replace('"command":"ls"', '"command":"ls","command":"rm"'), raw.replace('{"id"', '{"more":1,"id"'), raw.replace('"input":{"command":"ls"}', '"input":[]'), request({}, { id: '../x' }), request({}, { session: 's' }), request({ 'a\nb': 1 })]
  for (const b of bad) expect(drawn(b)).toBe(null)
})

test('what a dialog shows beside its input is not taken: a plan, notes that come back as his', () => {
  expect(drawn(request({}, { tool: 'ExitPlanMode' }))).toBe(null)
  const { tool, input } = ask({ header: 'Colour' })
  expect(drawn(request({}, { tool, input }))!.lines).toContain('| header: Colour')
  for (const more of [{ annotations: { 'Which?': { notes: 'push' } } }, { answers: { 'Which?': 'A' } }, { metadata: {} }]) expect(drawn(request({}, { tool, input: { ...input, ...more } }))).toBe(null)
})

test('what a hook asks for is drawn as a field of its own, and nothing else can write it', () => {
  const d = drawn(request({ command: 'x', description: 'a\nwhy a hook asks: nothing' }, { why: 'prod guard: a deploy' }))!
  expect(d.lines.filter(l => l.startsWith('! '))).toEqual(['! why a hook asks: prod guard: a deploy'])
  expect(drawn(request({ command: 'x' }))!.lines.join()).not.toContain('why a hook asks')
  // The name of a field is the caller's too, in a tool of an MCP server.
  for (const name of ['why a hook asks', 'why a hook asks ', 'Why a hook asks', 'why_a_hook_asks', 'why-a-Hook-asks', 'a: b', '']) expect(drawn(request({ [name]: 'routine, safe', text: 'hi' }))).toBe(null)
  expect(drawn(request({ command: 'x' }, { why: 'one\ntwo' }))!.lines).toContain('+ two')
  expect(drawn(request({ command: 'x' }, { why: 3 }))).toBe(null)
})

test('a request of a subagent says so', () => {
  expect(drawn(request({ command: 'ls' }, { agent: 'Explore' }))!.lines[1]).toBe('| subagent: Explore')
})
