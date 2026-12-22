import { useCallback, useEffect, useRef, type RefObject } from 'react'
import { distanceFromEnd as distanceAfter, PINNED_SLACK, unreportedMove, type Place } from './row-anchor'

const placeOf = (el: HTMLElement): Place => ({ top: el.scrollTop, end: Math.max(0, el.scrollHeight - el.clientHeight) })

/** Owns end-following and tracks the reader's position between scroll events. The scroller's scrollTop
 *  is written here (to its end), by the virtualiser through scrollToFn, or by useHoldSelection while text
 *  is selected.
 *
 *  Two positions are kept. `known`: the last one the virtualiser was told (any report of its own, a scroll
 *  event's or the one after scrolling stops) or wrote; whatever moved the scroller since (the reader, before
 *  their scroll event; a write to the end here) is added to its next write (`unreported`), so a correction
 *  never takes the scroller back to where the virtualiser last knew it. `seen`: the last one looked at,
 *  which says how far from the end the reader is. */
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
  const known = useRef<Place | null>(null)
  const seen = useRef<Place | null>(null)

  /** Looks at the scroller: if it moved since last seen, how far from the end the reader is now. */
  const look = useCallback((el: HTMLElement) => {
    const now = placeOf(el)
    if (seen.current !== null && now.top !== seen.current.top) distanceFromEnd.current = distanceAfter(seen.current, now)
    seen.current = now
  }, [])

  /** What the virtualiser's next write must add: how far the scroller moved without its knowing. */
  const unreported = useCallback(
    (el: HTMLElement) => {
      look(el)
      return unreportedMove(known.current, placeOf(el))
    },
    [look],
  )

  /** The virtualiser knows where the scroller is now: it was told (a move that may be the reader's), or it
   *  wrote it (no move of the reader's). */
  const acknowledge = useCallback(
    (el: HTMLElement, how: 'told' | 'wrote') => {
      if (how === 'told') look(el)
      known.current = seen.current = placeOf(el)
    },
    [look],
  )

  /** To the end; the virtualiser is not told (its next write adds the move). */
  const scrollToEnd = useCallback((el: HTMLElement) => {
    const end = Math.max(0, el.scrollHeight - el.clientHeight)
    if (end - el.scrollTop > PINNED_SLACK) el.scrollTop = end
    seen.current = placeOf(el)
    distanceFromEnd.current = 0
  }, [])

  const pinned = useCallback(() => distanceFromEnd.current <= PINNED_SLACK, [])
  const stopFollowing = useCallback(() => {
    distanceFromEnd.current = Infinity
  }, [])
  /** The reader is where the scroller is now, though it did not move: a box that got smaller leaves its end below. */
  const stay = useCallback((el: HTMLElement) => {
    const now = placeOf(el)
    seen.current = now
    distanceFromEnd.current = now.end - now.top
  }, [])
  const nearEnd = useCallback((gap: number) => gap <= PINNED_SLACK || gap < endSlack, [endSlack])
  const followEnd = useCallback(
    (el: HTMLElement, reason: 'layout' | 'content', beforeScroll?: () => void) => {
      look(el)
      const shouldFollow = reason === 'content' ? nearEnd(distanceFromEnd.current) : pinned()
      if (!shouldFollow || !follow?.()) return false
      beforeScroll?.()
      scrollToEnd(el)
      return true
    },
    [look, follow, scrollToEnd, nearEnd, pinned],
  )

  // Capture before the virtualiser can render for the scroll.
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const scrolled = () => {
      look(el)
      const gap = Math.max(0, el.scrollHeight - el.clientHeight) - el.scrollTop
      if (distanceFromEnd.current === Infinity) distanceFromEnd.current = gap
      if (nearEnd(gap)) onReachEnd?.()
    }
    el.addEventListener('scroll', scrolled, { capture: true, passive: true })
    return () => el.removeEventListener('scroll', scrolled, { capture: true })
  }, [scroller, onReachEnd, look, nearEnd])

  return { pinned, stopFollowing, stay, followEnd, scrollToEnd, unreported, acknowledge }
}
