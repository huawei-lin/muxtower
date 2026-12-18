import { arrayMove } from '@dnd-kit/sortable'
import { entryKey } from './facets'

/** One open session tab in the right-hand session pane. */
export interface SessionTab {
  /** Stable key: `entryKey(daemonId, sessionId)`. */
  key: string
  daemonId: string
  sessionId: string
  /** Last known session name, shown while loading or after a session ends. */
  name?: string
  /** Pinned tabs stay open and are never replaced by single-clicking another session. */
  pinned?: boolean
}

export interface OpenTabOptions {
  /** `replace` overwrites the currently active tab in place; `new` appends a new tab. */
  mode: 'replace' | 'new'
  /** The tab currently shown in the session pane, if any. */
  activeKey?: string
}

export interface CloseTabResult {
  tabs: SessionTab[]
  closedActive: boolean
  /** The tab to navigate to when the active tab was closed, or `null` when none remain. */
  next: SessionTab | null
}

/** Builds a tab descriptor from its daemon and session identifiers. */
export function makeSessionTab(daemonId: string, sessionId: string, name?: string): SessionTab {
  return { key: entryKey(daemonId, sessionId), daemonId, sessionId, ...(name ? { name } : {}) }
}

/** Extracts `{ daemonId, sessionId }` from an app session URL (e.g. a tapped notification), or `null`. */
export function parseSessionRoute(url: string, base = '/'): { daemonId: string; sessionId: string } | null {
  let pathname: string
  try {
    pathname = new URL(url, 'http://muxtower.local').pathname
  } catch {
    return null
  }
  const prefix = base.replace(/\/?$/, '/')
  if (!pathname.startsWith(prefix)) return null
  const parts = pathname.slice(prefix.length).split('/')
  if (parts.length === 5 && parts[4] === '') parts.pop()
  if (parts.length !== 4 || parts[0] !== 'd' || parts[2] !== 's' || !parts[1] || !parts[3]) return null
  try {
    const daemonId = decodeURIComponent(parts[1])
    const sessionId = decodeURIComponent(parts[3])
    if (!daemonId || !sessionId) return null
    return { daemonId, sessionId }
  } catch {
    return null
  }
}

/** Validates persisted tab entries from storage, dropping malformed or duplicate items. */
export function sanitizeTabs(raw: unknown): SessionTab[] {
  if (!Array.isArray(raw)) return []
  const seen = new Set<string>()
  const out: SessionTab[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const { daemonId, sessionId, name, pinned } = item as {
      daemonId?: unknown
      sessionId?: unknown
      name?: unknown
      pinned?: unknown
    }
    if (typeof daemonId !== 'string' || !daemonId || typeof sessionId !== 'string' || !sessionId) continue
    const key = entryKey(daemonId, sessionId)
    if (seen.has(key)) continue
    seen.add(key)
    out.push({
      key,
      daemonId,
      sessionId,
      ...(typeof name === 'string' && name ? { name } : {}),
      ...(pinned === true ? { pinned: true } : {}),
    })
  }
  return out
}

/**
 * Opens `target` in the tab list without creating duplicates:
 * - Already open: keeps its position and pin state (refreshing its cached name if provided).
 * - `mode: 'replace'`: replaces the active tab (or the last tab if `activeKey` is missing) in place,
 *   unless that tab is pinned — in which case `target` is appended as a new tab instead.
 * - `mode: 'new'`: appends `target` at the end.
 */
export function openTabInList(tabs: readonly SessionTab[], target: SessionTab, opts: OpenTabOptions): SessionTab[] {
  const existing = tabs.findIndex((t) => t.key === target.key)
  if (existing >= 0) {
    const current = tabs[existing]!
    if (!target.name || target.name === current.name) return tabs as SessionTab[]
    return tabs.map((t, i) => (i === existing ? { ...t, name: target.name } : t))
  }
  if (opts.mode === 'replace' && tabs.length > 0) {
    const activeIdx = opts.activeKey ? tabs.findIndex((t) => t.key === opts.activeKey) : -1
    const replaceIdx = activeIdx >= 0 ? activeIdx : tabs.length - 1
    if (!tabs[replaceIdx]?.pinned) return tabs.map((t, i) => (i === replaceIdx ? target : t))
  }
  return [...tabs, target]
}

/** Toggles `pinned` on the tab matching `key` (or appends `fallback` as pinned if not yet in `tabs`). */
export function togglePinTabInList(tabs: readonly SessionTab[], key: string, fallback?: SessionTab): SessionTab[] {
  const idx = tabs.findIndex((t) => t.key === key)
  if (idx < 0) return fallback ? [...tabs, { ...fallback, pinned: true }] : (tabs as SessionTab[])
  return tabs.map((t, i) => {
    if (i !== idx) return t
    if (t.pinned) {
      const { pinned: _, ...rest } = t
      return rest
    }
    return { ...t, pinned: true }
  })
}

/**
 * Removes `key` from `tabs`. When `key` was the active tab, picks the tab that slides into its slot,
 * else the one before it, else `null`.
 */
export function closeTabInList(tabs: readonly SessionTab[], key: string, activeKey?: string): CloseTabResult {
  const idx = tabs.findIndex((t) => t.key === key)
  if (idx < 0) return { tabs: tabs as SessionTab[], closedActive: false, next: null }
  const remaining = [...tabs.slice(0, idx), ...tabs.slice(idx + 1)]
  const closedActive = key === activeKey
  const next = closedActive ? (remaining[idx] ?? remaining[idx - 1] ?? null) : null
  return { tabs: remaining, closedActive, next }
}

/** Moves tab `fromKey` to `toKey`'s position. Returns the same array when nothing changes. */
export function reorderTabList(tabs: readonly SessionTab[], fromKey: string, toKey: string): SessionTab[] {
  if (fromKey === toKey) return tabs as SessionTab[]
  const from = tabs.findIndex((t) => t.key === fromKey)
  const to = tabs.findIndex((t) => t.key === toKey)
  if (from < 0 || to < 0) return tabs as SessionTab[]
  return arrayMove([...tabs], from, to)
}

/** Updates cached tab names from live session entries, keeping referential equality when unchanged. */
export function syncTabNames(tabs: readonly SessionTab[], names: ReadonlyMap<string, string>): SessionTab[] {
  let changed = false
  const next = tabs.map((tab) => {
    const live = names.get(tab.key)
    if (!live || live === tab.name) return tab
    changed = true
    return { ...tab, name: live }
  })
  return changed ? next : (tabs as SessionTab[])
}
