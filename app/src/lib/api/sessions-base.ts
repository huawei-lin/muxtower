import type { ServerFrame, Session } from './types'

type Whole = Extract<ServerFrame, { type: 'sessions' }>
export type SessionsChanges = Omit<Extract<ServerFrame, { type: 'sessions_changes' }>, 'type'>

/** More changes than this that do not fit within a minute: whole lists for the rest of the connection. */
const RESYNCS = 2
const RESYNC_WINDOW_MS = 60_000

/**
 * The list a `sessions_changes` frame makes of the one before it: `removed` left out, each of `changed` in its
 * place, or after the others when new, then all arranged as in `order` where that is given. Null when the frame
 * does not fit that list. A session that did not change stays the same object.
 */
export function applyChanges(base: Session[], { changed, removed, order }: SessionsChanges): Session[] | null {
  const byId = new Map(base.map((s) => [s.id, s]))
  if (byId.size !== base.length) return null
  for (const id of removed) if (!byId.delete(id)) return null
  const given = new Set<string>()
  for (const s of changed) {
    if (given.has(s.id)) return null
    given.add(s.id)
    byId.set(s.id, s) // one it has keeps its place, a new one goes last
  }
  if (!order) return [...byId.values()]
  if (order.length !== byId.size || new Set(order).size !== order.length) return null
  const made: Session[] = []
  for (const id of order) {
    const session = byId.get(id)
    if (!session) return null
    made.push(session)
  }
  return made
}

/**
 * The last session list a stream brought, which its changes build on. Only stream frames write it: the query
 * cache also holds what the app read or changed itself, so a list is never built from that one. `seq` names a
 * list and orders nothing: it is only ever compared for being the same.
 */
export class SessionsBase {
  private held: { seq: number; sessions: Session[] } | null = null
  /** Asked for a whole list: changes on their way since build on one it no longer has. */
  private waiting = false
  private readonly resyncs: number[] = []

  /** A new connection: whatever came before counts for nothing. */
  clear() {
    this.held = null
    this.waiting = false
  }

  /** A whole list; without a number (an older daemon's, or changes not asked for) nothing builds on it. */
  whole(frame: Whole) {
    this.waiting = false
    this.held = frame.seq == null ? null : { seq: frame.seq, sessions: frame.sessions }
  }

  /** Shows the list a frame makes, then keeps it: both or neither. `resync`: it did not fit. */
  take(frame: SessionsChanges, show: (sessions: Session[]) => void): 'shown' | 'ignored' | 'resync' {
    if (this.waiting) return 'ignored'
    try {
      const made = this.held?.seq === frame.base ? applyChanges(this.held.sessions, frame) : null
      if (made) {
        show(made)
        this.held = { seq: frame.seq, sessions: made }
        return 'shown'
      }
    } catch {
      // As one that does not fit.
    }
    this.held = null
    this.waiting = true
    return 'resync'
  }

  /** Whether to ask for changes once more, or (too many did not fit) for whole lists from now on. */
  again(at = Date.now()): boolean {
    while (this.resyncs.length && at - this.resyncs[0]! >= RESYNC_WINDOW_MS) this.resyncs.shift()
    this.resyncs.push(at)
    return this.resyncs.length <= RESYNCS
  }
}
