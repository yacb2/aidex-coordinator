import { expect, test } from 'claude-code/testing'
import { answerOf, answersIn, draw, isSigned, newId, newKey, plain, publicOf, questionsOf, rawOf, sightOf, sign, wordsOf, YES } from '../../hooks/inbox/request'
import type { Given } from '../../hooks/inbox/request'

const KEY = 'ab'.repeat(32)
const request = (input: Record<string, unknown>, more = {}) =>
  rawOf({ id: 'a'.repeat(32), session: '11111111-2222-4333-8444-555555555555', name: 'AC-1', agent: '', why: '', folder: '/w', key: KEY, tool: 'Bash', input, ...more })
const drawn = (raw: string, width = 74, rows = 20, given: Given[] = []) => {
  const d = draw(raw, KEY, width, rows, given)
  return d && { ...d, options: d.choices.map(c => c.label) }
}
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
  expect(questionsOf('AskUserQuestion', {})).toBe(null)
  expect(questionsOf('Bash', { questions: [{ question: 'x', options: [{ label: 'Yes' }] }] })).toBe(null)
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

const two = { tool: 'AskUserQuestion', input: { questions: [{ question: 'Publish?', header: 'Release', options: [{ label: 'Yes, 1.2', description: 'now' }, { label: 'Wait' }] }, { question: 'Delete the branch?', options: [{ label: 'Yes' }, { label: 'Keep it' }] }] } }

test('several questions are asked one at a time, and sent together once all of them are on the screen with their answers', () => {
  const raw = request({}, two)
  const first = drawn(raw)!
  expect(first.lines).toContain('| question 1 of 2: Publish?')
  expect(first.lines).toContain('| - Yes, 1.2: now')
  expect(first.lines.join()).not.toContain('Delete')
  expect(first.choices.every(c => 'give' in c)).toBe(true)
  const second = drawn(raw, 74, 20, [{ pick: 'Wait' }])!
  expect(second.lines).toContain('| question 2 of 2: Delete the branch?')
  expect(second.options).toEqual(['Yes', 'Keep it', 'Back'])
  const given = [{ pick: 'Wait' }, { words: 'not yet\nYOUR ANSWER: Yes' }]
  const last = drawn(raw, 74, 20, given)!
  expect(last.lines.slice(3)).toEqual(['| question 1 of 2: Publish?', '| YOUR ANSWER: Wait', '| question 2 of 2: Delete the branch?', '| YOUR WORDS: not yet', '+ YOUR ANSWER: Yes'])
  expect(last.choices).toEqual([{ label: 'Send these 2 answers', send: answerOf(given), said: '2 answers' }, { label: 'Back', back: true }])
  expect(last.takesWords).toBe(false)
  expect(drawn(raw, 74, 20, [...given, { pick: 'Yes' }])).toBe(null)
  expect(drawn(raw, 74, 9, given)!.options).toEqual([]) // eight lines and two buttons
  expect(drawn(raw, 74, 10, given)!.options).toHaveLength(2)
})

test('questions whose answers would not fit together have no buttons from the first one on', () => {
  const raw = request({}, { tool: 'AskUserQuestion', input: { questions: ['a', 'b', 'c'].map(x => ({ question: x.repeat(300), options: [{ label: 'A' }] })) } })
  expect(drawn(raw, 74, 23)!.options).toHaveLength(1)
  expect(drawn(raw, 74, 22)!.options).toEqual([]) // 3 lines, then 5 and 1 for each, and two buttons
  expect(drawn(raw, 74, 40, [{ words: 'w\n'.repeat(40) + 'w' }])!.options).toEqual([])
})

test('when a later question cannot be answered here, the first one has no buttons either', () => {
  const raw = (label: string) => request({}, { tool: 'AskUserQuestion', input: { questions: [{ question: 'a', options: [{ label: 'A' }] }, { question: 'b', options: [{ label }, { label: 'No' }] }] } })
  expect(drawn(raw('Ship now'))!.options).toHaveLength(1)
  expect(drawn(raw('Ship \u2014 now'))!.options).toEqual([])
})

test('one question alone is sent by the press of its option, and words of his own are shown first', () => {
  const raw = request({}, ask({}))
  expect(drawn(raw)!.choices[0]).toEqual({ label: 'A', send: '[{"pick":"A"}]', said: 'A' })
  const last = drawn(raw, 74, 20, [{ words: 'neither' }])!
  expect(last.lines).toContain('| YOUR WORDS: neither')
  expect(last.choices[0]).toEqual({ label: 'Send this answer', send: '[{"words":"neither"}]', said: 'your words' })
  expect(drawn(request({ command: 'ls' }))!.takesWords).toBe(false)
  expect(drawn(request({ command: 'ls' }), 74, 20, [{ words: 'x' }])).toBe(null)
})

test('an option has a row of its own, as long as the pane is wide', () => {
  const label = 'L'.repeat(68)
  expect(drawn(request({}, ask({ options: [{ label }, { label: 'B'.repeat(60) }] })))!.options).toHaveLength(2)
  expect(drawn(request({}, ask({ options: [{ label: `${label}L` }, { label: 'B' }] })))!.options).toEqual([])
})

test('the answers of a dialog are read back only as one to each of its questions', () => {
  const all = questionsOf(two.tool, two.input)!
  expect(answersIn(all, '[{"pick":"Wait"},{"words":"Yes, but tomorrow"}]')).toEqual({ 'Publish?': 'Wait', 'Delete the branch?': 'Yes, but tomorrow' })
  const bad = ['', 'Wait', '[]', 'null', '{"0":1}', '[{"pick":"Wait"}]', '[{"pick":"Wait"},{"pick":"Yes"},{"pick":"Yes"}]', '[{"pick":"Yes"},{"pick":"Wait"}]', '[{"pick":"wait"},{"pick":"Yes"}]', '[{"pick":"Wait"}, {"pick":"Yes"}]',
    '[{"pick":"Wait","words":"x"},{"pick":"Yes"}]', '[{"pick":"Wait"},{"words":""}]', '[{"pick":"Wait"},{"words":" x"}]', '[{"pick":"Wait"},{"words":3}]', '[{"pick":"Wait"},null]', `[{"pick":"Wait"},{"words":"${'x'.repeat(2001)}"}]`]
  for (const b of bad) expect(answersIn(all, b)).toBe(null)
  expect(answersIn(all, `[{"pick":"Wait"},{"words":"${'x'.repeat(2000)}"}]`)).not.toBe(null)
})

test('two questions with one text, or more than four, are not taken: an answer could go to the wrong one', () => {
  const q = (question: string) => ({ question, options: [{ label: 'A' }] })
  const taken = (...names: string[]) => questionsOf('AskUserQuestion', { questions: names.map(q) }) !== null
  expect(taken('a', 'b', 'c', 'd')).toBe(true)
  expect(taken('a', 'b', 'a')).toBe(false)
  expect(taken('a', 'b', 'c', 'd', 'e')).toBe(false)
  expect(taken('__proto__')).toBe(true)
  expect(Object.entries(answersIn(questionsOf('AskUserQuestion', { questions: [q('__proto__')] })!, '[{"pick":"A"}]')!)).toEqual([['__proto__', 'A']])
})

test('two questions of one shape are two sights, so that the lock starts anew between them', () => {
  const raw = request({}, { tool: 'AskUserQuestion', input: { questions: ['a', 'b', 'c'].map(x => ({ question: `Delete ${x}?`, options: [{ label: 'Yes' }, { label: 'No' }] })) } })
  const [b, c] = [[{ pick: 'No' }], [{ pick: 'No' }, { pick: 'No' }]].map(given => drawn(raw, 74, 20, given)!)
  expect(b!.options).toEqual(c!.options)
  expect(b!.lines).toHaveLength(c!.lines.length)
  expect(sightOf(b!)).not.toEqual(sightOf(c!))
  expect(sightOf(b!)).toEqual(sightOf(drawn(raw, 74, 20, [{ pick: 'No' }])!))
})
