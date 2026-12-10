import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'

const KEPT = 300

/** The team groups the reader opened in a conversation, on this device (`<daemon>/<session>/<group key>`):
 *  closed is the default, so only the open ones are kept, the latest `KEPT`. */
interface TeamOpen {
  open: string[]
  set: (key: string, open: boolean) => void
}

export const useTeamOpen = create<TeamOpen>()(
  persist(
    (set) => ({
      open: [],
      set: (key, open) =>
        set((s) => {
          const others = s.open.filter((k) => k !== key)
          if (!open) return others.length === s.open.length ? s : { open: others }
          return s.open.includes(key) ? s : { open: [...others, key].slice(-KEPT) }
        }),
    }),
    {
      name: 'muxtower.team-open',
      merge: (persisted, current) => {
        const out = mergeWithDefaults(persisted, current)
        return { ...out, open: Array.isArray(out.open) ? out.open.filter((k) => typeof k === 'string') : [] }
      },
    },
  ),
)
