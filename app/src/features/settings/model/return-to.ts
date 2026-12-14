import { useNavigate, useRouter, type AnyRouter } from '@tanstack/react-router'
import { useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import { create } from 'zustand'
import { daemonKey } from '@/lib/query'

/** Where Settings' close (✕, Escape) goes: the place the app was on when Settings was entered from outside it
 *  (a session with its view, the list, the Inbox…), as its href; null where Settings was opened directly
 *  (the session list then). Kept for this page's life only. */
export const useSettingsReturn = create<{ href: string | null }>(() => ({ href: null }))

export const inSettings = (pathname: string) => pathname === '/settings' || pathname.startsWith('/settings/')

/** The old addresses that only redirect into Settings (`/daemons`, a daemon's settings): never a place to go back to. */
const redirectsToSettings = (pathname: string) => pathname === '/daemons' || /^\/daemons\/[^/]+\/settings\/?$/.test(pathname)

/** Keeps `useSettingsReturn` up to date: on each navigation that ends in Settings coming from outside it, the
 *  place it came from (a redirect resolves once, at its end, so a `/daemons` link counts from where it was
 *  followed). Moves within Settings keep it. Returns the unsubscribe. */
export function watchSettingsReturn(router: AnyRouter): () => void {
  return router.subscribe('onResolved', ({ fromLocation, toLocation }) => {
    if (!inSettings(toLocation.pathname)) return
    if (fromLocation && inSettings(fromLocation.pathname)) return
    const from = fromLocation && !redirectsToSettings(fromLocation.pathname) ? fromLocation.href : null
    useSettingsReturn.setState({ href: from })
  })
}

/** Mounted once, in the app shell: watches every navigation for the place Settings is entered from. */
export function useWatchSettingsReturn() {
  const router = useRouter()
  useEffect(() => watchSettingsReturn(router), [router])
}

/** Whether the place is a session its hub no longer lists (deleted meanwhile). Read from the sessions already
 *  fetched, at the moment of closing: a session or hub not known here counts as still there. */
export function goneSession(href: string, queries: QueryClient): boolean {
  const match = /^\/d\/([^/?#]+)\/s\/([^/?#]+)/.exec(href)
  if (!match) return false
  const [daemonId, sessionId] = [decodeURIComponent(match[1]!), decodeURIComponent(match[2]!)]
  const sessions = queries.getQueryData<{ id: string }[]>(daemonKey(daemonId, 'sessions'))
  return Array.isArray(sessions) && !sessions.some((s) => s.id === sessionId)
}

/** Closes Settings: back to the place it was entered from, else (opened directly, or that session gone) the
 *  session list. */
export function useCloseSettings(): () => void {
  const navigate = useNavigate()
  const queries = useQueryClient()
  return useCallback(() => {
    const href = useSettingsReturn.getState().href
    void (href && !goneSession(href, queries) ? navigate({ href }) : navigate({ to: '/' }))
  }, [navigate, queries])
}

/** Escape closes Settings (`close`) where nothing else takes it (`escapeTakenElsewhere`). */
export function useEscapeCloses(close: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || escapeTakenElsewhere(e)) return
      e.preventDefault()
      close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [close])
}

/** Whether an Escape belongs to something else: a field (the search box clears itself), or a dialog or menu open. */
export function escapeTakenElsewhere(e: KeyboardEvent): boolean {
  if (e.defaultPrevented) return true
  const target = e.target instanceof Element ? e.target : null
  if (target?.closest('input, textarea, select')) return true
  if (target instanceof HTMLElement && target.isContentEditable) return true // any editable kind (plaintext-only too)
  return document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]') !== null
}
