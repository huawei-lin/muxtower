import { create } from 'zustand'
import { useBackLayer } from '@/components/ui/back-stack'
import type { Pull } from '@/components/ui/gesture'

/**
 * The one drawer: the panes the layout leaves out (`usePanes`), laid out as they would dock. With the
 * list in it (beside an open session it would leave), it is the list's drawer, the sidebar beside the
 * list from `md` (`sidebarSlot`, where the root shell puts the sidebar); else the sidebar's alone. Open
 * or not, and the `Pull` that opens it with the finger (a swipe right on the session or the list).
 *
 * On a phone the list's drawer has no room for the sidebar beside it: there the sidebar is one level
 * further left, a drawer of its own over the list's (`sidebarOpen`, pulled by a swipe right on the list,
 * `sidebarPull`), and each level closes on its own (Back, Esc, a swipe left, a tap outside).
 */
interface LayoutDrawer {
  open: boolean
  /** Closing also closes the sidebar over it. */
  setOpen: (open: boolean) => void
  pull: Pull | null
  setPull: (pull: Pull | null) => void
  /** Inside the list's drawer: where the sidebar goes, beside the list. */
  sidebarSlot: HTMLElement | null
  setSidebarSlot: (el: HTMLElement | null) => void
  /** On a phone, the sidebar open over the list's drawer (the second level). */
  sidebarOpen: boolean
  setSidebarOpen: (open: boolean) => void
  sidebarPull: Pull | null
  setSidebarPull: (pull: Pull | null) => void
}

export const useLayoutDrawer = create<LayoutDrawer>()((set) => ({
  open: false,
  setOpen: (open) => set(open ? { open } : { open, sidebarOpen: false }),
  pull: null,
  setPull: (pull) => set({ pull }),
  sidebarSlot: null,
  setSidebarSlot: (sidebarSlot) => set({ sidebarSlot }),
  sidebarOpen: false,
  setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
  sidebarPull: null,
  setSidebarPull: (sidebarPull) => set({ sidebarPull }),
}))

/** How many drawer levels are open: 0, 1 (the drawer), 2 (the sidebar over the list's, on a phone). */
export const drawerDepth = (s: Pick<LayoutDrawer, 'open' | 'sidebarOpen'>) => (s.open ? (s.sidebarOpen ? 2 : 1) : 0)

/** Back closes the drawer, a level at a time, instead of leaving the page: each open level is a layer of the
 *  back stack (`components/ui/back-stack.ts`), with a history entry Back pops. Closed any other way (Esc, a
 *  tap outside, a swipe, a layout picked), its entry is taken back, unless a link inside the drawer closed it
 *  (the drawer's links replace the top entry). */
export function useDrawerHistory(active: boolean) {
  const depth = useLayoutDrawer((s) => (active ? drawerDepth(s) : 0))
  useBackLayer(depth >= 1, () => useLayoutDrawer.getState().setOpen(false))
  useBackLayer(depth >= 2, () => useLayoutDrawer.getState().setSidebarOpen(false))
}
