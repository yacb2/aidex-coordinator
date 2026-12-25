// Text that others wrote, before it is drawn or opened.
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]+/g
const MAX = 200

export function clean(value: unknown, max = MAX): string {
  const text = typeof value === 'string' ? value.replace(CONTROL, ' ').trim() : ''
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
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
