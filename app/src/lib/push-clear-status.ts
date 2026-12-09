import type { PushLogRecord } from './push-log'

/** How far back a clear that failed still counts: after that, a later clear has long since had its chance. */
export const FAILURE_WINDOW_MS = 24 * 60 * 60_000

/** Whether this device takes notifications away when asked, from its push log (`push-log.ts`):
 *  `none`: nothing logged yet; `idle`: pushes, but nothing on screen yet to clear; `working`: what it was
 *  asked to clear went (`lastClearedAt`: the latest); `failing`: `count` notifications it was asked to clear
 *  in the last `FAILURE_WINDOW_MS` stayed (`lastAt`: the latest such clear). */
export type PushClearStatus =
  { kind: 'none' } | { kind: 'idle' } | { kind: 'working'; lastClearedAt: number } | { kind: 'failing'; count: number; lastAt: number }

const clears = (r: PushLogRecord) => r.event === 'show' || r.event === 'clear' || r.event === 'sweep'

/** The tags a clear (record `i`, oldest first) was asked to take away and did not. A tag kept on purpose
 *  (`held`: one stays on screen, `keepOne`) is not one; neither is a tag that was not on screen (nothing to
 *  take away). Failed: on screen and neither replaced nor closed, or replaced or closed but listed again by a
 *  later clear without having been shown again in between. */
export function failedTags(records: readonly PushLogRecord[], i: number): string[] {
  const r = records[i]!
  if (!clears(r)) return []
  const listed = new Set(r.present.map((n) => n.tag))
  const failed: string[] = []
  for (const tag of new Set(r.asked)) {
    if (r.held.includes(tag) || !listed.has(tag)) continue
    if (!r.replaced.includes(tag) && !r.closed.includes(tag)) {
      failed.push(tag)
      continue
    }
    if (stillListed(records, i, tag)) failed.push(tag)
  }
  return failed
}

/** Whether the next clear after record `i` lists `tag` again, with no push shown under it in between (a show
 *  lists its own tag: it was just shown again). */
function stillListed(records: readonly PushLogRecord[], i: number, tag: string): boolean {
  for (const later of records.slice(i + 1)) {
    if (later.event === 'show' && later.tag === tag) return false
    if (!clears(later)) continue
    return later.present.some((n) => n.tag === tag)
  }
  return false
}

/** This device's clearing, from its push log (oldest first, as `readPushLog` gives it). */
export function pushClearStatus(records: readonly PushLogRecord[], now = Date.now()): PushClearStatus {
  if (!records.length) return { kind: 'none' }
  let count = 0
  let lastAt = 0
  let lastClearedAt = 0
  records.forEach((r, i) => {
    if (!clears(r)) return
    if (r.closed.length || r.replaced.length) lastClearedAt = Math.max(lastClearedAt, r.at)
    if (now - r.at > FAILURE_WINDOW_MS) return
    const failed = failedTags(records, i).length
    if (failed) {
      count += failed
      lastAt = Math.max(lastAt, r.at)
    }
  })
  if (count) return { kind: 'failing', count, lastAt }
  return lastClearedAt ? { kind: 'working', lastClearedAt } : { kind: 'idle' }
}

/** "just now", "3 min ago", "2 h ago", "4 days ago". */
export function agoText(at: number, now = Date.now()): string {
  const minutes = Math.floor(Math.max(0, now - at) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.floor(hours / 24)
  return `${days} day${days === 1 ? '' : 's'} ago`
}

/** The status in one plain line. */
export function pushClearText(status: PushClearStatus, now = Date.now()): string {
  switch (status.kind) {
    case 'none':
      return 'Notifications: none on this device yet'
    case 'idle':
      return 'Notifications: none to clear on this device yet'
    case 'working':
      return `Notifications: clearing works (last cleared ${agoText(status.lastClearedAt, now)})`
    case 'failing':
      return `${pushClearAlert(status)} (last ${agoText(status.lastAt, now)}). Details below.`
  }
}

/** What is wrong, said where Diagnostics is folded; null while nothing is. */
export function pushClearAlert(status: PushClearStatus): string | null {
  return status.kind === 'failing' ? `${status.count} notification${status.count === 1 ? '' : 's'} could not be cleared` : null
}
