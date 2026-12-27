// Text that others wrote, before it is drawn or opened.
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]+/g
const MAX = 200

export function clean(value: unknown, max = MAX): string {
  const text = typeof value === 'string' ? value.replace(CONTROL, ' ').trim() : ''
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

const PATH = /^(?:\/(?:Users|home)\/[^/]+\/.|\/(?:private|tmp|var)\/.|~\/.|\.[^/]*\/.*\.[a-z]\w*$|(?:\/|[^/.]+\/).*\.(?:html|md)$)/
const PATH_WORDS = /^[\p{L}\p{N}_.@+~/-]+$/u

/** Each path of a file in the text becomes its last part. A web address, a route and words with slashes between them stay. */
export function shorten(text: string): string {
  return text.replace(/\S+/g, word => {
    let from = 0
    let to = word.length
    while (from < to && '"\'`(['.includes(word[from]!)) from++
    while (to > from && '"\'`)].,:;'.includes(word[to - 1]!)) to--
    const path = word.slice(from, to)
    if (path.length > 1000 || !PATH_WORDS.test(path) || !PATH.test(path)) return word
    const name = path.split('/').filter(n => n !== '').at(-1)!
    return word.slice(0, from) + name + (path.endsWith('/') ? '/' : '') + word.slice(to)
  })
}

/** The normalised address, or null for anything that is not a web page. */
export function webHref(value: unknown): string | null {
  if (typeof value !== 'string') return null
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null
  } catch {
    return null
  }
}
