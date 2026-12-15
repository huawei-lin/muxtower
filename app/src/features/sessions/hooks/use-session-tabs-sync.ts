import { useEffect, useRef } from 'react'
import { entryKey, type SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/**
 * Keeps the persisted session tab bar synchronized with the active session route and live session names:
 * - Normal navigation replaces the active tab (even after switching folders/scopes in the sidebar);
 *   only explicit new-tab actions (`openTab(..., { mode: 'new' })`) append another tab.
 * - Live session renames propagate into cached tab titles without triggering redundant renders.
 */
export function useSessionTabsSync(open: { daemonId: string; sessionId: string } | undefined, entries: SessionEntry[], active: boolean) {
  const namesRef = useRef<Map<string, string>>(new Map())
  const daemonId = open?.daemonId
  const sessionId = open?.sessionId

  useEffect(() => {
    const next = new Map<string, string>()
    for (const entry of entries) next.set(entry.key, entry.session.name)
    namesRef.current = next
    if (active && next.size) useSessionTabs.getState().syncNames(next)
  }, [active, entries])

  useEffect(() => {
    if (!active || !daemonId || !sessionId) return
    const key = entryKey(daemonId, sessionId)
    const liveName = namesRef.current.get(key)
    useSessionTabs.getState().openTab(makeSessionTab(daemonId, sessionId, liveName), { mode: 'replace' })
  }, [active, daemonId, sessionId])
}
