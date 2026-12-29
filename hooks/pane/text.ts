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

const LINK_MAX = 40

/** A short label for a web address that `webHref` gave. */
export function linkLabel(href: string): string {
  const url = new URL(href)
  const hub = url.hostname === 'github.com' ? /^\/[^/]+\/([^/]+)\/(?:pull|issues)\/(\d+)\/?$/.exec(url.pathname) : null
  if (hub !== null) return clean(`${hub[1]}#${hub[2]}`)
  const path = url.pathname.replace(/\/$/, '')
  const full = url.host + path
  return clean(path === '' || full.length <= LINK_MAX ? full : `${url.host}/…/${path.split('/').at(-1)}`, 60)
}

/** Lines of items joined by ` · `, broken between items only: one wider than `width` has a line of its own. */
export function wrapItems<T extends { text: string }>(items: T[], width: number): T[][] {
  const lines: T[][] = []
  let used = 0
  for (const item of items) {
    const next = used + 3 + item.text.length
    if (lines.length > 0 && next <= width) {
      lines.at(-1)!.push(item)
      used = next
    } else {
      lines.push([item])
      used = item.text.length
    }
  }
  return lines
}
