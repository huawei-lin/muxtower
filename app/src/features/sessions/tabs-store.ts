import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { safeJSONStorage } from '@/lib/safe-storage'
import {
  closeTabInList,
  openTabInList,
  reorderTabList,
  sanitizeTabs,
  syncTabNames,
  type CloseTabResult,
  type OpenTabOptions,
  type SessionTab,
} from './model/tabs'

interface SessionTabsState {
  /** Whether the right-side session pane shows a multi-tab bar on desktop/tablet (Daemons › Session tabs). */
  enabled: boolean
  /** Open session tabs in display order (persisted per browser). */
  tabs: SessionTab[]
  setEnabled: (enabled: boolean) => void
  openTab: (target: SessionTab, opts: OpenTabOptions) => void
  closeTab: (key: string, activeKey?: string) => CloseTabResult
  reorderTabs: (fromKey: string, toKey: string) => void
  syncNames: (names: ReadonlyMap<string, string>) => void
}

/** Per-browser multi-tab state for the right-side session pane. */
export const useSessionTabs = create<SessionTabsState>()(
  persist(
    (set, get) => ({
      enabled: true,
      tabs: [],
      setEnabled: (enabled) => set({ enabled }),
      openTab: (target, opts) =>
        set((s) => {
          const tabs = openTabInList(s.tabs, target, opts)
          return tabs === s.tabs ? s : { tabs }
        }),
      closeTab: (key, activeKey) => {
        const result = closeTabInList(get().tabs, key, activeKey)
        if (result.tabs !== get().tabs) set({ tabs: result.tabs })
        return result
      },
      reorderTabs: (fromKey, toKey) =>
        set((s) => {
          const tabs = reorderTabList(s.tabs, fromKey, toKey)
          return tabs === s.tabs ? s : { tabs }
        }),
      syncNames: (names) =>
        set((s) => {
          const tabs = syncTabNames(s.tabs, names)
          return tabs === s.tabs ? s : { tabs }
        }),
    }),
    {
      name: 'muxtower.session-tabs',
      version: 1,
      storage: safeJSONStorage(),
      partialize: (s) => ({ enabled: s.enabled, tabs: s.tabs }),
      merge: (persisted, current) => {
        const out = mergeWithDefaults(persisted, current)
        const raw = persisted && typeof persisted === 'object' ? (persisted as Record<string, unknown>) : {}
        return {
          ...out,
          enabled: typeof raw.enabled === 'boolean' ? raw.enabled : true,
          tabs: sanitizeTabs(raw.tabs),
        }
      },
    },
  ),
)
