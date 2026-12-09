/**
 * Which tags this device's service worker showed a notification under, and which it closed since (or saw
 * tapped or dismissed), per push registration. Kept because the registration's own list
 * (`getNotifications()`) forgets notifications that are still on screen (Chromium drops its row after 7 days,
 * or when the worker is registered again): the app reads this to clear those by tag (`clearTags`), and a
 * clear skips a tag known closed instead of showing it again only to close it. Stays on this device (full
 * tags: a trigger's carries its name); the newest KEPT records.
 */
import { idbRing } from './idb-ring'

export const KEPT = 500

export interface TagRecord {
  /** The registration's scope (one per daemon). */
  scope: string
  tag: string
  /** Epoch ms. */
  at: number
  /** Shown (true), or closed, tapped or dismissed (false). */
  shown: boolean
}

/** Each tag's latest record, for one scope. */
export function latestByTag(records: readonly TagRecord[], scope: string): Map<string, TagRecord> {
  const latest = new Map<string, TagRecord>()
  for (const r of records) if (r.scope === scope && typeof r.tag === 'string') latest.set(r.tag, r)
  return latest
}

/** Tags shown and not closed since: what may still be on screen. */
export const stillShown = (latest: Map<string, TagRecord>) => [...latest.values()].filter((r) => r.shown)

/** Tags closed (or tapped, dismissed) and not shown since. */
export const goneTags = (latest: Map<string, TagRecord>) => new Set([...latest.values()].filter((r) => !r.shown).map((r) => r.tag))

const ring = idbRing<TagRecord>('muxtower-shown-tags', KEPT)

/** Notes these tags shown or gone; never throws. */
export async function noteTags(scope: string, tags: readonly string[], shown: boolean, at = Date.now()): Promise<void> {
  for (const tag of tags) await ring.add({ scope, tag, at, shown })
}

/** Each tag's latest record for this scope. */
export async function readTags(scope: string): Promise<Map<string, TagRecord>> {
  return latestByTag(
    (await ring.all()).map((r) => r.record),
    scope,
  )
}
