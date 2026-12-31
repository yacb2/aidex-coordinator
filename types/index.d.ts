/** What a worker knows of its prompt box: a text is written there, and one was put aside (ctrl+s) and is still out of it. */
export type Draft = { isWritten: boolean; isAside: boolean }

/** A request of a worker, as its text, and how and when it ended: '' while it waits. */
export type Asked = { raw: string; end: string; endedAt: number }

export type Who = {
  kind: 'coordinator' | 'worker' | 'named' | 'none'
  name: string
  coordinator: string
  coordinatorWhy?: string
  coordinatorId?: string
  /** name as a report may write it -> the plugin's name */
  events: Record<string, string>
  todo: boolean
  /** The profile names a status_command. */
  status?: boolean
  /** The profile asks for a row for each session, not only totals. */
  rows?: boolean
  /** The folder where a worker says whether its prompt box is empty. */
  drafts?: string
  /** The folder with the first prompt of each worker that was opened and did not take it yet. */
  prompts?: string
  /** The folder of the requests that the owner answers in the coordinator's pane; empty when the profile has it off. */
  inbox?: string
  tags: string
}

export type Ask = { group: string; at: number | null; text: string }

export type Listed = {
  name: string
  status: string
  waitingFor: string | null
  updatedAt: number | null
  id: string | null
  questions: { event: string; label: string; body: string; at: number | null }[]
  ownerAt: number | null
  text: string | null
  textAt?: number | null
  waitsOn?: string[] | null
  /** Of a parked one: what a turn that the owner did not begin wrote at length. */
  lastText?: string | null
  lastTextAt?: number | null
  error: string | null
  partial: boolean
  report: { event: string; body: string; at: number | null } | null
  asks: Ask[]
}

/** An open question to the owner, or a block: held from a report or from the sweep until something settles it. */
export type Held = {
  name: string
  kind: 'NEEDS-OWNER' | 'PAGE-READY' | 'block'
  /** The session's id where two have one name, else ''. */
  id: string
  text: string
  at: number
  /** It came by a handoff: when the owner's first message there was written, which opened the session and answers nothing; null until it is seen. */
  openedAt?: number | null
  /** When that handoff was heard: a line the successor already had says nothing of it. */
  movedAt?: number
  /** The line that came with it did not stand for it, and still does not. */
  isBeside?: boolean
}

/** A session whose turn a No from the pane stopped, and `what` the No was to. `isSeen`: a sweep since then found it at rest, in a status that began `since`. */
export type Stopped = { name: string; id: string; what: string; at: number; isSeen: boolean; since?: number }

/** Up to when what a session asked is settled, by class. */
export type Marks = { question?: number; note?: number; block?: number; maybe?: number }

export type LineGroup = 'NEEDS_YOU' | 'WORKING' | 'WAITING_ON_OTHERS' | 'IDLE' | 'PARKED'

/** What the coordinator says of a session, and what is `missing` for it to finish; `openedAt` and `movedAt` as in `Held`. */
export type Line = { group: LineGroup; text: string; missing?: string; at: number; openedAt?: number | null; movedAt?: number }

/** `gloss`, `note`, `since`, `asked` (when the question it stands for was) and `minutes` are what only a day command says. */
export type Item = {
  text: string; label: string | null; gloss: string | null; named: string[]; session: string | null; url: string | null
  at: number | null; note: string | null; asked: number | null; since: string | null; minutes: number | null
}

export type DayView = {
  isApp: boolean; items: Item[]; waiting: number; unread: number; lines: string[]
  unavailable: string[]; at: number | null; notice: string | null
}

export type StatusColor = 'error' | 'warning' | 'success' | 'suggestion' | 'dim'

export type StatusItem = { text: string; color: StatusColor | null }

/** What the status_command printed; with `error` the last read failed and `rows` is empty. */
export type Status = { title: string; at: number | null; rows: { label: string; items: StatusItem[] }[]; error: string | null }

export type Board = {
  held: Record<string, Held>
  marks: Record<string, Marks>
  lines: Record<string, Line>
  stopped: Stopped[]
  sessions: Listed[]
  /** Every name that a sweep listed: one that never was may work outside the project roots. */
  known: string[]
  detached: string[]
  missed: number[]
  /** Sessions in a terminal that the profile leaves out: nothing of them is drawn or told. Its name may be another session's too. */
  leftOut: string[]
  sweptAt: number | null
  sweepError: string | null
  day: DayView | null
  dayError: string | null
  status: Status | null
}

/** The part of the board that outlives the process of the coordinator. */
export type Kept = Pick<Board, 'held' | 'marks' | 'lines' | 'known'> & { stopped?: Stopped[] }

declare module 'claude-code' {
  interface PluginState {
    'aidex-coordinator': { board: Shaped<Board>; kept: Shaped<Kept | null>; unreached: Shaped<string[]>; draft: Shaped<Draft>; requests: Shaped<Asked[]> }
  }
}
