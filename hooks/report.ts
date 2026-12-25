// The words of the automatic report. The hooks that send it are in register.tsx.
export const PARK_WAKE = '[park-watcher] WAKE'
export const SUCCESSOR_KICKOFF = 'Continue from the handoff brief.'
const MAX_TEXT = 200

export function summary(answer: string): string {
  const flat = answer.replace(/\s+/g, ' ').trim()
  if (flat === '') return '(no text)'
  return flat.length > MAX_TEXT ? `${flat.slice(0, MAX_TEXT - 1)}…` : flat
}

/** The project's own word for an event of the plugin, where it has one. */
export function ownName(events: Record<string, string>, event: string): string {
  return Object.keys(events).find(written => events[written] === event && written !== event) ?? event
}

/** Matches a report at the start of a message, of one of the event names; hyphens may be written as spaces. */
export function reportPattern(events: Record<string, string>): RegExp {
  const names = Object.keys(events).map(n => n.replace(/-/g, '[- ]'))
  return new RegExp(`^\\[[^\\]\\n]+\\] (${names.join('|') || '(?!)'}):`)
}
