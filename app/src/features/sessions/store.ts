import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { GroupBy } from './model/query'
import type { ListSearch } from './model/search'
import type { NewSessionPreset } from './model/new-here'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { safeJSONStorage } from '@/lib/safe-storage'
import type { SessionRef } from './model/chip-switch'

interface ListPrefs {
  /** How the list is grouped when the URL does not say, as chosen in its menu; null until chosen
   *  (`DEFAULT_GROUP` then). Read through `groupOf`: a value an older app wrote is taken as it means, never
   *  rewritten. */
  group: GroupBy | string | null
  setGroup: (group: GroupBy) => void
  /** Devices whose folders are folded away in the sidebar. */
  folded: string[]
  toggleFolded: (device: string) => void
  /** Groups and folder sections of the list that are collapsed (`foldKey`). */
  collapsed: string[]
  toggleCollapsed: (key: string) => void
}

/** Names a list group, or one of its sections, for `collapsed`: per grouping, so collapsing "Idle" by
 *  status leaves a device of that name alone. */
export { foldKey } from './model/list'

const toggle = (list: string[], item: string) => (list.includes(item) ? list.filter((i) => i !== item) : [...list, item])

export const useListPrefs = create<ListPrefs>()(
  persist(
    (set) => ({
      group: null,
      setGroup: (group) => set({ group }),
      folded: [],
      toggleFolded: (device) => set((s) => ({ folded: toggle(s.folded, device) })),
      collapsed: [],
      toggleCollapsed: (key) => set((s) => ({ collapsed: toggle(s.collapsed, key) })),
    }),
    { name: 'muxtower.list', version: 1, merge: mergeWithDefaults },
  ),
)

interface ListMemory {
  /** Where each list was scrolled to. */
  positions: Record<string, number>
  /** What the list last showed, so coming back from elsewhere (Daemons) shows it again. */
  lastSearch: ListSearch
  /** The session open last (its list key): a phone's list, a page of its own, still marks it once back. */
  lastOpen?: string
}

/** Remembered for this visit only (not persisted). */
export const useListMemory = create<ListMemory>()(() => ({ positions: {}, lastSearch: {} }))

export type SessionView = 'terminal' | 'conversation'
const VIEWS_KEPT = 300

interface SessionViews {
  /** Per session (`entryKey`): the view the owner last chose, terminal or conversation. */
  views: Record<string, SessionView>
  setView: (key: string, view: SessionView) => void
}

/** The view a session shows: the one the owner left it on; else its conversation when it has one (a choice made
 *  on another session never carries over: a fresh session opens on its conversation, the first page); its
 *  terminal when it has no conversation, its conversation when it has no screen. */
export function shownView(chosen: SessionView | undefined, has: { screen: boolean; conversation: boolean }): SessionView {
  if (!has.screen) return 'conversation'
  if (!has.conversation) return 'terminal'
  return chosen ?? 'conversation'
}

/** Which view of a session it opens on: the one the owner left it on (`shownView`). */
export const useSessionViews = create<SessionViews>()(
  persist(
    (set) => ({
      views: {},
      setView: (key, view) =>
        set((s) => {
          const { [key]: _, ...rest } = s.views // to the end: the oldest go first
          const kept = Object.entries(rest).slice(-(VIEWS_KEPT - 1))
          return { views: { ...Object.fromEntries(kept), [key]: view } }
        }),
    }),
    { name: 'muxtower.views', version: 1, merge: mergeWithDefaults },
  ),
)

interface NewSessionPrefs {
  /** The agent (runtime name) a new session was last started with: what the dialog offers first. */
  runtime: string
  setRuntime: (runtime: string) => void
}

export const useNewSessionPrefs = create<NewSessionPrefs>()(
  persist(
    (set) => ({
      runtime: 'claude-code',
      setRuntime: (runtime) => set({ runtime }),
    }),
    { name: 'muxtower.new-session', version: 1, merge: mergeWithDefaults },
  ),
)

/** A new session asked for from somewhere that is not a dialog's own trigger (a row's or the session's
 *  menu, a list header): where it starts. `NewSessionHost` opens the dialog for it, one at a time. */
interface NewSessionRequest {
  preset: NewSessionPreset | null
  /** Counts the requests, so each opens a fresh dialog. */
  n: number
  start: (preset: NewSessionPreset) => void
  close: () => void
}

export const useNewSessionRequest = create<NewSessionRequest>()((set) => ({
  preset: null,
  n: 0,
  start: (preset) => set((s) => ({ preset, n: s.n + 1 })),
  close: () => set({ preset: null }),
}))

interface ChipSwitchPrefs {
  /** A sideways wheel over the list (a mouse's thumb wheel, Shift and the wheel) switches the chip of the
   *  second row (Settings › Sessions › Session list). */
  wheel: boolean
  setWheel: (on: boolean) => void
}

export const useChipSwitchPrefs = create<ChipSwitchPrefs>()(
  persist(
    (set) => ({
      wheel: true,
      setWheel: (wheel) => set({ wheel }),
    }),
    { name: 'muxtower.chip-switch', version: 1, merge: mergeWithDefaults, partialize: (s) => ({ wheel: s.wheel }) },
  ),
)

interface ChipMemory {
  /** Per chip of the second row (its id; `NO_CHIP` for none, "All"): the session opened last while it was
   *  chosen, which choosing it again opens beside the list (`chipLanding`). */
  last: Record<string, SessionRef>
  remember: (chip: string, session: SessionRef) => void
}

/** Per browser; a browser that keeps nothing (storage refused) remembers for this visit only. */
export const useChipMemory = create<ChipMemory>()(
  persist(
    (set) => ({
      last: {},
      remember: (chip, session) =>
        set((s) => {
          const was = s.last[chip]
          if (was?.daemonId === session.daemonId && was.sessionId === session.sessionId) return s
          return { last: { ...s.last, [chip]: session } }
        }),
    }),
    {
      name: 'muxtower.chip-memory',
      version: 1,
      storage: safeJSONStorage(),
      merge: mergeWithDefaults,
      partialize: (s) => ({ last: s.last }),
    },
  ),
)
