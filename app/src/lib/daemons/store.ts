import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { useShallow } from 'zustand/react/shallow'
import { forgetAttachments, useAttachmentDrafts } from '../attachment-drafts'
import { randomId } from '@/lib/id'
import { isActive, useFallback, withDirect, type DirectNode } from './fallback'
import type { Daemon } from './types'
import { mergeWithDefaults } from '../persist-merge'

interface DaemonsState {
  daemons: Daemon[]
  add: (daemon: Omit<Daemon, 'id'>) => Daemon
  update: (id: string, patch: Partial<Omit<Daemon, 'id'>>) => void
  remove: (id: string) => void
  /** The computers joined to hub `hubId` as the hub handed them over, to reach directly while it is down. */
  setDirect: (hubId: string, found: DirectNode[]) => void
  /** This browser was asked once to get notified (`FirstVisitPrompt`): either answer, and never again. */
  pushPrompted: boolean
  setPushPrompted: () => void
}

export const normalizeUrl = (url: string) => url.trim().replace(/\/+$/, '')

export const useDaemonsStore = create<DaemonsState>()(
  persist(
    (set, get) => ({
      daemons: [],
      pushPrompted: false,
      setPushPrompted: () => set({ pushPrompted: true }),
      add: (input) => {
        const url = normalizeUrl(input.url)
        const existing = get().daemons.find((d) => d.url === url)
        if (existing) {
          const merged = { ...existing, ...input, url, token: input.token ?? existing.token }
          if (input.token) merged.rejected = false // a fresh token from pairing
          set((s) => ({ daemons: s.daemons.map((d) => (d.id === existing.id ? merged : d)) }))
          return merged
        }
        const daemon: Daemon = { ...input, url, id: randomId() }
        set((s) => ({ daemons: [...s.daemons, daemon] }))
        return daemon
      },
      update: (id, patch) =>
        set((s) => ({
          daemons: s.daemons.map((d) => (d.id === id ? { ...d, ...patch, url: patch.url ? normalizeUrl(patch.url) : d.url } : d)),
        })),
      remove: (id) => set((s) => ({ daemons: s.daemons.filter((d) => d.id !== id && d.via !== id) })),
      setDirect: (hubId, found) =>
        set((s) => {
          const hub = s.daemons.find((d) => d.id === hubId)
          return hub ? { daemons: withDirect(s.daemons, hub, found) } : s
        }),
    }),
    { name: 'muxtower.daemons', version: 1, merge: mergeWithDefaults },
  ),
)

// Upload ids belong to a pairing. A hub can be paired again with the same id, and forgetting
// one also removes its direct nodes. Merely switching to or from a fallback keeps both drafts.
useDaemonsStore.subscribe(({ daemons }, previous) => {
  if (daemons === previous.daemons || !useAttachmentDrafts.getState().size) return
  const changed = new Set<string>()
  for (const old of previous.daemons) {
    const next = daemons.find((d) => d.id === old.id)
    if (!next?.token || next.rejected || next.url !== old.url || next.token !== old.token) changed.add(old.id)
  }
  for (const { id, via } of previous.daemons) {
    if (changed.has(id) || (via && changed.has(via))) forgetAttachments((key) => key.startsWith(id + '/'))
  }
})

/** Daemons this device talks to now: paired, the token not rejected, and a hub's node (`via`) only while
 *  its hub is down (`fallback.ts`). */
export function usePairedDaemons() {
  const down = useFallback((f) => f.down)
  return useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.token !== null && !d.rejected && isActive(d, down))))
}

/** The daemons this device paired with itself: not the hub's nodes it reaches only while their hub is down. */
export const useOwnDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => !d.via)))
export const useRejectedDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.rejected && !d.via)))

/** Called when a daemon answers 401: its token was revoked, so further requests would only be counted as
 *  failed logins by the daemon's proxy (fail2ban). */
export function markRejected(id: string) {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === id)
  if (daemon && !daemon.rejected) useDaemonsStore.getState().update(id, { rejected: true })
}
export const useUnpairedDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.token === null)))
export const useDaemon = (id: string) => useDaemonsStore((s) => s.daemons.find((d) => d.id === id))
