import { useEffect, useRef } from 'react'
import { create } from 'zustand'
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

/** Marks a history entry this pushed for a drawer level. */
const LEVEL = 'muxtowerDrawer'

/** Back closes the drawer, a level at a time, instead of leaving the page: while a level is open (and
 *  `active`, a drawer at all) the page has a history entry for it, which Back pops. Closed any other way
 *  (Esc, a tap outside, a swipe, a layout picked), those entries are taken back, unless a link inside a
 *  drawer closed it (the link replaces the top entry; taking one back too, before the router has replaced
 *  it, went a page too far); an entry left behind by that (the list's, under the sidebar's) is stepped
 *  over when Back reaches it. */
export function useDrawerHistory(active: boolean) {
  const depth = useLayoutDrawer((s) => (active ? drawerDepth(s) : 0))
  const entries = useRef<string[]>([]) // the page each level's entry was pushed on, the lowest first
  const ours = useRef(0) // popstates this caused itself (taking entries back)
  const linked = useRef(-Infinity) // when a link inside a drawer was last followed

  useEffect(() => {
    const click = (e: MouseEvent) => {
      const el = e.target instanceof Element ? e.target : null
      if (el?.closest('[data-drawer] a[href]')) linked.current = performance.now()
    }
    const pop = () => {
      if (ours.current) return void ours.current--
      if (entries.current.length) {
        entries.current.pop()
        const s = useLayoutDrawer.getState()
        if (entries.current.length && s.sidebarOpen) s.setSidebarOpen(false)
        else s.setOpen(false)
      } else if ((history.state as Record<string, unknown> | null)?.[LEVEL]) {
        history.back() // a level's entry its drawer left behind, closed by a link: nothing to show
      }
    }
    window.addEventListener('popstate', pop)
    document.addEventListener('click', click, true) // before the link's own handler navigates
    return () => {
      window.removeEventListener('popstate', pop)
      document.removeEventListener('click', click, true)
    }
  }, [])

  useEffect(() => {
    const list = entries.current
    while (list.length < depth) {
      history.pushState({ ...(history.state as object | null), [LEVEL]: list.length + 1 }, '', location.href)
      list.push(location.href)
    }
    if (list.length <= depth) return
    const dropped = list.splice(depth)
    const top = dropped[dropped.length - 1]
    if (performance.now() - linked.current < 1000) return // a link closed it: the router replaces the top entry
    // Something else that left the page closes it as it goes too: then there is nothing to take back.
    window.setTimeout(() => {
      if (location.href !== top) return
      ours.current++
      if (dropped.length === 1) history.back()
      else history.go(-dropped.length)
    }, 50)
  }, [depth])
}
