import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { safeJSONStorage } from '@/lib/safe-storage'

/** This device's Daemons page preferences: whether Diagnostics is open (folded by default; a link into it
 *  opens it). Kept in localStorage through `safeJSONStorage`, so a browser that refuses it only forgets. */
export const useDaemonsPagePrefs = create<{
  diagnosticsOpen: boolean
  setDiagnosticsOpen: (open: boolean) => void
}>()(
  persist(
    (set) => ({
      diagnosticsOpen: false,
      setDiagnosticsOpen: (diagnosticsOpen) => set({ diagnosticsOpen }),
    }),
    {
      name: 'muxtower.daemons-page',
      version: 1,
      storage: safeJSONStorage(),
      merge: mergeWithDefaults,
    },
  ),
)
