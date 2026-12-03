import { useCallback, useEffect, useRef, type RefObject } from 'react'

const endOffset = (el: HTMLElement) => Math.max(0, el.scrollHeight - el.clientHeight)

export function useScrollFollow(scroller: RefObject<HTMLElement | null>, atEnd: boolean, follow?: () => boolean, onReachEnd?: () => void) {
  const atEndNow = useRef(atEnd)
  const position = useRef<{ top: number; end: number } | null>(null)

  // A resize or growing content can move the end while scrollTop stays put. A reader can move
  // scrollTop before the browser delivers its scroll event. Compare to the last acknowledged
  // position or our own write, allowing for the browser clamping to a shorter scroll range.
  const readerMoved = useCallback((el: HTMLElement) => {
    const top = el.scrollTop
    const previous = position.current
    if (!previous || top === previous.top) return false
    const end = endOffset(el)
    const atLiveEnd = end - top <= 1
    const reachedPreviousEnd = top > previous.top && Math.abs(top - previous.end) <= 1
    atEndNow.current = atLiveEnd || reachedPreviousEnd
    if (atLiveEnd && top < previous.top) {
      position.current = { top, end }
      return false
    }
    return true
  }, [])

  const recordPosition = useCallback((el: HTMLElement) => {
    position.current = { top: el.scrollTop, end: endOffset(el) }
  }, [])

  const scrollToEnd = useCallback((el: HTMLElement) => {
    const end = endOffset(el)
    if (end - el.scrollTop > 1) el.scrollTop = end
    position.current = { top: el.scrollTop, end }
    atEndNow.current = true
  }, [])

  const followEnd = useCallback(
    (el: HTMLElement, beforeScroll?: () => void) => {
      const moved = readerMoved(el)
      if (!atEndNow.current || !follow?.()) {
        if (!moved) recordPosition(el)
        return false
      }
      beforeScroll?.()
      scrollToEnd(el)
      return true
    },
    [readerMoved, follow, recordPosition, scrollToEnd],
  )

  // Capture before the virtualiser can render for the scroll. Its writes also check the live position
  // so a measurement cannot apply a correction based on a viewport the reader has already left.
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const scrolled = () => {
      readerMoved(el)
      recordPosition(el)
      if (atEndNow.current) onReachEnd?.()
    }
    el.addEventListener('scroll', scrolled, { capture: true, passive: true })
    return () => el.removeEventListener('scroll', scrolled, { capture: true })
  }, [scroller, onReachEnd, readerMoved, recordPosition])

  return { atEndNow, followEnd, scrollToEnd, readerMoved, recordPosition }
}
