import { useCallback, useEffect, useRef, type RefObject } from 'react'

/** How long a selection that was just let go (Reply: the message box takes the focus and the keyboard comes
 *  up) is still held where it was. */
export const HOLD_AFTER_MS = 1500

/** Where the selection was: its top and bottom in the scroller's content, the top's place on screen (from
 *  the visual viewport's top), and the scroller's and the visual viewport's heights and its scrollTop then. */
interface Held {
  y: number
  bottom: number
  screen: number
  ch: number
  vh: number
  at: number
}

/** Keeps text selected inside `ref` (a scroller) where it is on screen while the scroller or the visual
 *  viewport changes size: on a phone, starting a selection takes the focus from the message box, so the
 *  keyboard goes down just as the finger lands, and Reply brings it up again. A scroller that grows keeps its
 *  scrollTop, clamped at its end: read at the bottom, everything slides down by the keyboard's height and
 *  the text leaves the finger (scroll anchoring does not cover a scroller's own size). So on such a resize
 *  the scroller is scrolled by the shift; where its end leaves no room, a slack below the content makes it
 *  (padding, kept only while it shows: trimmed as the reader scrolls, taken up by the next shrink, dropped
 *  by `release`). A shrink keeps what was selected in view. Held while the selection lasts and for
 *  `HOLD_AFTER_MS` after. A keyboard that comes up later still (a slow or busy phone) finds what was selected
 *  brought into view too, unless the reader has moved on (scrolled, or pressed anywhere but the field they are
 *  writing in); any other resize is left to the browser. `onLate`: told after each such late hold, even one that
 *  needed no scroll: the reader is there, not at the end, for what follows the end. */
export function useHoldSelection(ref: RefObject<HTMLElement | null>, onLate?: () => void): { release: () => void; holding: () => boolean } {
  const lateRef = useRef(onLate)
  useEffect(() => {
    lateRef.current = onLate
  }, [onLate])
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
    let movedOn = false // since the selection was let go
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
        held = { y, bottom: y + rect.height, screen: rect.top - vvTop(), ch: el.clientHeight, vh: vvHeight(), at: el.scrollTop }
        selecting = true
        movedOn = false
        return
      }
      if (selecting) {
        selecting = false
        until = performance.now() + HOLD_AFTER_MS
      }
      if (held && holding()) settled(held)
      else {
        // Scrolled since: no longer what is being read. But at the end with no press nor wheel, it is the view that
        // followed its end again once the time was up (the quote above the message box had taken room): not the reader.
        const followed = !movedOn && el.scrollHeight - el.clientHeight - el.scrollTop <= 1
        if (held && el.scrollTop !== held.at && !followed) held = null
        trim()
      }
    }
    const hold = () => {
      // Only a smaller viewport is a keyboard: the box alone gets smaller as the message box grows with its draft.
      const late = held !== null && !movedOn && vvHeight() < held.vh
      if (!held || (!holding() && !late)) {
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
      if (!holding()) lateRef.current?.()
    }
    const settled = (h: Held) => {
      h.screen = boxTop() + h.y - el.scrollTop
      h.ch = el.clientHeight
      h.vh = vvHeight()
      h.at = el.scrollTop
    }
    // A scroll with the sizes unchanged is the reader's (or the selection's own); with them changed, it is the
    // browser's clamp after a resize not handled yet, or iOS panning the page while its keyboard moves.
    const scrolled = () => (held && (el.clientHeight !== held.ch || vvHeight() !== held.vh) ? hold() : record())

    // A press while the selection is there is on it, or on what acts on it (Reply); one in the field that has the focus
    // may be what brings the keyboard up.
    const pressed = (e: Event) => {
      if (
        !selecting &&
        !(e.target instanceof Node && document.activeElement !== document.body && document.activeElement?.contains(e.target))
      )
        movedOn = true
    }

    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(hold)
    observer?.observe(el, { box: 'border-box' }) // not the content box, which the slack changes
    document.addEventListener('selectionchange', record)
    document.addEventListener('pointerdown', pressed, true)
    el.addEventListener('wheel', pressed, { passive: true }) // scrolling as a finger's press starts one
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
      document.removeEventListener('pointerdown', pressed, true)
      el.removeEventListener('wheel', pressed)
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
