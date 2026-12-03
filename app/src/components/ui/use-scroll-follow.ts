import { useCallback, useEffect, useRef, type RefObject } from 'react'

const PINNED_SLACK = 1

const endOffset = (el: HTMLElement) => Math.max(0, el.scrollHeight - el.clientHeight)

/** Owns end-following and tracks the reader's position between scroll events. The scroller's scrollTop
 *  is written here, by the virtualiser through scrollToFn, or by useHoldSelection while text is selected. */
export function useScrollFollow(
  scroller: RefObject<HTMLElement | null>,
  {
    atEnd,
    endSlack,
    follow,
    onReachEnd,
  }: {
    atEnd: boolean
    endSlack: number
    follow?: () => boolean
    onReachEnd?: () => void
  },
) {
  const distanceFromEnd = useRef(atEnd ? 0 : Infinity)
  const position = useRef<{ top: number; end: number } | null>(null)

  // A resize or growing content can move the end while scrollTop stays put. A reader can move
  // scrollTop before the browser delivers its scroll event. Compare to the last acknowledged
  // position or our own write, allowing for the browser clamping to a shorter scroll range.
  const readerMoved = useCallback((el: HTMLElement) => {
    const top = el.scrollTop
    const previous = position.current
    if (!previous || top === previous.top) return 0
    const end = endOffset(el)
    // Content can grow in the commit that first samples the scroll. The reader could only
    // scroll against the previous end until then.
    const gap = Math.max(0, end - top)
    distanceFromEnd.current = Math.min(gap, Math.abs(previous.end - top))
    if (gap <= PINNED_SLACK && top < previous.top) {
      position.current = { top, end }
      return 0
    }
    return top - previous.top
  }, [])

  const recordPosition = useCallback((el: HTMLElement) => {
    position.current = { top: el.scrollTop, end: endOffset(el) }
  }, [])

  const scrollToEnd = useCallback((el: HTMLElement) => {
    const end = endOffset(el)
    if (end - el.scrollTop > PINNED_SLACK) el.scrollTop = end
    position.current = { top: el.scrollTop, end }
    distanceFromEnd.current = 0
  }, [])

  const pinned = useCallback(() => distanceFromEnd.current <= PINNED_SLACK, [])
  const stopFollowing = useCallback(() => {
    distanceFromEnd.current = Infinity
  }, [])
  const nearEnd = useCallback((gap: number) => gap <= PINNED_SLACK || gap < endSlack, [endSlack])
  const followEnd = useCallback(
    (el: HTMLElement, reason: 'layout' | 'content', beforeScroll?: () => void) => {
      const moved = readerMoved(el)
      const shouldFollow = reason === 'content' ? nearEnd(distanceFromEnd.current) : pinned()
      if (!shouldFollow || !follow?.()) {
        if (!moved) recordPosition(el)
        return false
      }
      beforeScroll?.()
      scrollToEnd(el)
      return true
    },
    [readerMoved, follow, recordPosition, scrollToEnd, nearEnd, pinned],
  )

  // Capture before the virtualiser can render for the scroll.
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const scrolled = () => {
      readerMoved(el)
      recordPosition(el)
      const gap = endOffset(el) - el.scrollTop
      if (distanceFromEnd.current === Infinity) distanceFromEnd.current = gap
      if (nearEnd(gap)) onReachEnd?.()
    }
    el.addEventListener('scroll', scrolled, { capture: true, passive: true })
    return () => el.removeEventListener('scroll', scrolled, { capture: true })
  }, [scroller, onReachEnd, readerMoved, recordPosition, nearEnd])

  return { pinned, stopFollowing, followEnd, scrollToEnd, readerMoved, recordPosition }
}
