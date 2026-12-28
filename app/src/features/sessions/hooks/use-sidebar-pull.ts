import { useEffect, type RefObject } from 'react'
import { axisOf, holdScroll, onTouchOver, sideways, Speed } from '@/components/ui/gesture'
import { useLayoutDrawer } from '@/lib/layout-drawer'

/** Touches starting this close to the screen's left edge are the system's (Android's and iOS's back). */
export const EDGE_PX = 24

/** Whether a swipe right that began here may pull the sidebar open: not at the screen's edge, not on
 *  what moves sideways itself (the chip rows, `data-own-swipe`; anything that scrolls sideways and can
 *  still go that way), not on a list row showing its actions. */
export function startsPull(target: EventTarget | null, x: number, root: HTMLElement): boolean {
  if (x < EDGE_PX) return false
  const el = target instanceof Element ? target : null
  if (el?.closest('[data-own-swipe], [data-swipe-open]')) return false
  return !sideways(target, root, 1)
}

/** Whether a swipe right that began outside the list, at `x`, may pull the sidebar all the same: the list is
 *  still sliding back to where the finger is (a drawer that pushed it aside just shut: Back, then a quick swipe,
 *  lands left of where the list is yet, on the page's shell). Not on another dialog (an open drawer's own swipes
 *  are its own), and never where `startsPull` says no (the edge, what swipes or scrolls sideways itself), so
 *  the two cannot part if something is ever drawn left of the list. */
export function startsPullBeside(target: EventTarget | null, x: number, root: HTMLElement): boolean {
  if (x >= root.getBoundingClientRect().left) return false
  const dialog = target instanceof Element ? target.closest('[role="dialog"]') : null
  return (!dialog || dialog.contains(root)) && startsPull(target, x, root)
}

/** A swipe right on the session list (`el`), anywhere but where `startsPull` says no, pulls the sidebar
 *  open with the finger: one level up, as a swipe right in a session pulls the list. `over`: the list is in
 *  its drawer (a phone, a session open), so the sidebar is the drawer over it (`sidebarPull`), not the one. */
export function useSidebarPull(el: RefObject<HTMLElement | null>, active: boolean, over = false) {
  useEffect(() => {
    const root = el.current
    if (!active || !root) return
    let g: { x: number; y: number; axis?: 'x' | 'y'; speed: Speed } | null = null
    const pull = () => (over ? useLayoutDrawer.getState().sidebarPull : useLayoutDrawer.getState().pull)
    const down = (e: TouchEvent) => {
      if (e.touches.length > 1 && g?.axis === 'x') return // another finger: the pull goes on to its end
      const t = e.touches[0]
      const may = (t: Touch) =>
        e.target instanceof Node && root.contains(e.target)
          ? startsPull(e.target, t.clientX, root)
          : startsPullBeside(e.target, t.clientX, root)
      g = e.touches.length === 1 && t && may(t) ? { x: t.clientX, y: t.clientY, speed: new Speed() } : null
      if (g && t) g.speed.add(t.clientX)
      if (g) onTouchOver(e.target, up)
    }
    const move = (e: TouchEvent) => {
      const t = e.touches[0]
      if (!g || !t) return
      const dx = t.clientX - g.x
      g.speed.add(t.clientX)
      if (!g.axis) {
        g.axis = axisOf(dx, t.clientY - g.y)
        if (!g.axis) return
        if (g.axis === 'y' || dx < 0 || !pull()) {
          g = null // a scroll, or a swipe left (a row's actions): not the sidebar's
          return
        }
      }
      pull()?.move(Math.max(0, dx))
    }
    const up = (e: TouchEvent) => {
      const swipe = g
      g = null
      if (swipe?.axis !== 'x') return
      const t = e.changedTouches[0]
      if (e.type === 'touchcancel') return pull()?.end(0, 0) // the system took it: back shut
      if (t) swipe.speed.add(t.clientX)
      pull()?.end(Math.max(0, (t?.clientX ?? swipe.x) - swipe.x), swipe.speed.get())
    }
    // On the document, not the list: a swipe begun beside the list while it slides back into place
    // (`startsPullBeside`) has its events go to what it began on.
    const doc = root.ownerDocument
    doc.addEventListener('touchstart', down, { passive: true })
    doc.addEventListener('touchmove', move, { passive: true })
    doc.addEventListener('touchend', up)
    doc.addEventListener('touchcancel', up)
    const release = holdScroll(root, () => g?.axis === 'x')
    return () => {
      if (g?.axis === 'x') pull()?.end(0, 0) // the list gone mid-pull: the sidebar is not left half out
      g = null
      release()
      doc.removeEventListener('touchstart', down)
      doc.removeEventListener('touchmove', move)
      doc.removeEventListener('touchend', up)
      doc.removeEventListener('touchcancel', up)
    }
  }, [el, active, over])
}
