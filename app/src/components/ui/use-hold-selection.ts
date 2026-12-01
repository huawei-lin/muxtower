import { useCallback, useEffect, useRef, type RefObject } from 'react'

/** How long a selection that was just let go (Reply: the message box takes the focus and the keyboard comes
 *  up) is still held where it was. */
export const HOLD_AFTER_MS = 1500

/** Where the selection was: its top and bottom in the scroller's content, the top's place on screen (from
 *  the visual viewport's top), and the scroller's and the visual viewport's heights then. */
interface Held {
  y: number
  bottom: number
  screen: number
  ch: number
  vh: number
}

/** Keeps text selected inside `ref` (a scroller) where it is on screen while the scroller or the visual
 *  viewport changes size: on a phone, starting a selection takes the focus from the message box, so the
 *  keyboard goes down just as the finger lands, and Reply brings it up again. A scroller that grows keeps its
 *  scrollTop, clamped at its end: read at the bottom, everything slides down by the keyboard's height and
 *  the text leaves the finger (scroll anchoring does not cover a scroller's own size). So on such a resize
 *  the scroller is scrolled by the shift; where its end leaves no room, a slack below the content makes it
 *  (padding, kept only while it shows: trimmed as the reader scrolls, taken up by the next shrink, dropped
 *  by `release`). A shrink keeps what was selected in view. Held while the selection lasts and for
 *  `HOLD_AFTER_MS` after; any other resize is left to the browser. */
export function useHoldSelection(ref: RefObject<HTMLElement | null>): { release: () => void; holding: () => boolean } {
  const releaseRef = useRef<() => void>(() => {})
  const holdingRef = useRef<() => boolean>(() => false)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const vv = window.visualViewport
    const base = el.style.paddingBottom
    const basePx = parseFloat(getComputedStyle(el).paddingBottom) || 0
    let held: Held | null = null
    let selecting = false
    let until = 0
    let slack = 0

    const vvTop = () => vv?.offsetTop ?? 0
    const vvHeight = () => vv?.height ?? window.innerHeight
    const boxTop = () => el.getBoundingClientRect().top - vvTop()
    const setSlack = (px: number) => {
      const next = Math.max(0, Math.ceil(px))
      if (next === slack) return
      slack = next
      el.style.paddingBottom = slack ? `${basePx + slack}px` : base
    }
    const holding = () => held !== null && (selecting || performance.now() < until)
    const selected = () => {
      const selection = document.getSelection()
      if (!selection || selection.isCollapsed || !selection.rangeCount) return null
      const range = selection.getRangeAt(0)
      return el.contains(range.commonAncestorContainer) ? range.getBoundingClientRect() : null
    }
    // Only the slack still on screen is kept: what is scrolled away goes without moving anything.
    const trim = () => {
      if (!slack) return
      const end = el.scrollHeight - slack
      setSlack(Math.min(slack, el.scrollTop + el.clientHeight - end))
    }
    const record = () => {
      const rect = selected()
      if (rect) {
        const y = rect.top - vvTop() - boxTop() + el.scrollTop
        held = { y, bottom: y + rect.height, screen: rect.top - vvTop(), ch: el.clientHeight, vh: vvHeight() }
        selecting = true
        return
      }
      if (selecting) {
        selecting = false
        until = performance.now() + HOLD_AFTER_MS
      }
      if (held && holding()) settled(held)
      else {
        held = null
        trim()
      }
    }
    const hold = () => {
      if (!held || !holding()) {
        held = null
        return trim()
      }
      // Still selected: where it is now in the content (it may have reflowed, a Fold unfolding).
      const rect = selected()
      if (rect) {
        held.y = rect.top - vvTop() - boxTop() + el.scrollTop
        held.bottom = held.y + rect.height
      }
      let want = boxTop() + held.y - held.screen
      // Smaller now: what was selected stays in view, its top first.
      want = Math.max(want, held.bottom - el.clientHeight)
      want = Math.max(0, Math.min(want, held.y))
      setSlack(want - (el.scrollHeight - slack - el.clientHeight))
      el.scrollTop = want
      settled(held)
    }
    const settled = (h: Held) => {
      h.screen = boxTop() + h.y - el.scrollTop
      h.ch = el.clientHeight
      h.vh = vvHeight()
    }
    // A scroll with the sizes unchanged is the reader's (or the selection's own); with them changed, it is the
    // browser's clamp after a resize not handled yet, or iOS panning the page while its keyboard moves.
    const scrolled = () => (held && (el.clientHeight !== held.ch || vvHeight() !== held.vh) ? hold() : record())

    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(hold)
    observer?.observe(el, { box: 'border-box' }) // not the content box, which the slack changes
    document.addEventListener('selectionchange', record)
    el.addEventListener('scroll', scrolled, { passive: true })
    vv?.addEventListener('resize', hold)
    vv?.addEventListener('scroll', scrolled)
    holdingRef.current = holding
    releaseRef.current = () => {
      held = null
      selecting = false
      setSlack(0)
    }
    return () => {
      observer?.disconnect()
      document.removeEventListener('selectionchange', record)
      el.removeEventListener('scroll', scrolled)
      vv?.removeEventListener('resize', hold)
      vv?.removeEventListener('scroll', scrolled)
      el.style.paddingBottom = base
      holdingRef.current = () => false
      releaseRef.current = () => {}
    }
  }, [ref])

  return {
    release: useCallback(() => releaseRef.current(), []),
    holding: useCallback(() => holdingRef.current(), []),
  }
}
