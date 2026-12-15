import { useEffect, useRef } from 'react'
import { entryKey, type SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/**
 * Keeps the persisted session tab bar synchronized with the active session route and live session names:
 * - Opening a session replaces the previously active tab (or activates it if already open; or appends if
 *   no session was active). Callers wanting a new tab call `openTab(tab, { mode: 'new' })` before navigating.
 * - Live session renames propagate into cached tab titles without triggering redundant renders.
 */
export function useSessionTabsSync(open: { daemonId: string; sessionId: string } | undefined, entries: SessionEntry[], active: boolean) {
  const prevKeyRef = useRef<string | undefined>(undefined)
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
    if (!active || !daemonId || !sessionId) {
      prevKeyRef.current = undefined
      return
    }
    const key = entryKey(daemonId, sessionId)
    const liveName = namesRef.current.get(key)
    useSessionTabs.getState().openTab(makeSessionTab(daemonId, sessionId, liveName), {
      mode: 'replace',
      activeKey: prevKeyRef.current,
    })
    prevKeyRef.current = key
  }, [active, daemonId, sessionId])
}
