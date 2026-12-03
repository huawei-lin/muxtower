import {
  defaultRangeExtractor,
  elementScroll,
  measureElement,
  observeElementOffset,
  observeElementRect,
  useVirtualizer,
  type Range,
  type Virtualizer,
} from '@tanstack/react-virtual'
import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react'
import { useScrollFollow } from './use-scroll-follow'

/** The space between rows (and above the first, below the last): 12 px, as `gap-3`/`p-3`. */
const GAP = 12
/** Rows drawn beyond the visible ones, each way: a short scroll or a find in page near the view lands on
 *  drawn rows. Only one at first: the list shows sooner, and the rest come once the page is idle. */
const OVERSCAN = 8
const OVERSCAN_FIRST = 1
/** A list this short is drawn whole: everything in the page, as without a virtualiser. */
export const WHOLE_UNDER = 40

/** What a list's owner can ask of it. */
export interface VirtualRowsHandle {
  /** Brings a row into view (drawn first if it was not). */
  scrollToIndex: (index: number, align?: 'start' | 'center' | 'end') => void
  followEnd: (beforeScroll?: () => void) => boolean
  scrollToEnd: () => void
}

/**
 * A long list in a scroller, drawn only where it is seen (TanStack Virtual): the rows in view and `OVERSCAN`
 * each way (one, until the page is first idle); each one measured as drawn, so rows of any height (Markdown,
 * pictures loading) take their real place, and a row changing height above the view, or at the end while
 * the view is there (`anchorTo: 'end'`), moves nothing on screen. Rows a selection covers stay drawn while it
 * lasts (copying, the selection's handles and `useHoldSelection` need them), and so do `keep`. Under
 * `WHOLE_UNDER` rows everything is drawn. `atEnd`: shown from its end at first (a conversation); `follow`:
 * kept there while it says so. Rows are placed in the list's own box, which takes the scroller's whole
 * width: the scroller gives the side padding.
 */
export function VirtualRows({
  scroller,
  count,
  keyOf,
  estimate,
  render,
  keep,
  atEnd = false,
  endSlack = 1,
  follow,
  onReachEnd,
  handle,
}: {
  scroller: RefObject<HTMLElement | null>
  count: number
  keyOf: (index: number) => string
  estimate: (index: number) => number
  render: (index: number) => ReactNode
  keep?: number[]
  atEnd?: boolean
  /** Distance from the end that still follows new content and counts as a return to the end. */
  endSlack?: number
  /** Whether the view follows the list's end now: rows measured (taller or shorter than guessed, pictures
   *  loading) keep it at the end. */
  follow?: () => boolean
  onReachEnd?: () => void
  handle?: Ref<VirtualRowsHandle>
}) {
  const selected = useSelectedRows(scroller)
  const { pinned, stopFollowing, followEnd, scrollToEnd, readerMoved, recordPosition } = useScrollFollow(scroller, {
    atEnd,
    endSlack,
    follow,
    onReachEnd,
  })
  const rangeExtractor = useCallback(
    (range: Range) => {
      if (range.count < WHOLE_UNDER) return Array.from({ length: range.count }, (_, i) => i)
      const shown = new Set(defaultRangeExtractor(range))
      if (selected) for (let i = selected[0]; i <= Math.min(selected[1], range.count - 1); i++) shown.add(i)
      for (const i of keep ?? []) if (i >= 0 && i < range.count) shown.add(i)
      if (range.count && pinned() && follow?.()) shown.add(range.count - 1) // followed: never dropped as rows measure
      return [...shown].sort((a, b) => a - b)
    },
    [selected, keep, follow, pinned],
  )

  // Start at the end before the virtualiser reads the scroller and chooses its first rows.
  const first = useRef(atEnd)
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    if (first.current) scrollToEnd(el)
    first.current = false
    // The virtualiser anchors rows as they change height.
    const was = el.style.overflowAnchor
    el.style.overflowAnchor = 'none'
    return () => void (el.style.overflowAnchor = was)
  }, [scroller, scrollToEnd])

  // The virtualiser subscribes once per scroller, while the follow policy can change.
  const followOnResize = useRef(followEnd)
  useLayoutEffect(() => {
    followOnResize.current = followEnd
  }, [followEnd])

  const settled = useIdle()
  const rebasingCorrection = useRef(false)
  const virtualizer = useVirtualizer({
    count,
    getScrollElement: () => scroller.current,
    estimateSize: estimate,
    getItemKey: keyOf,
    rangeExtractor,
    overscan: settled ? OVERSCAN : OVERSCAN_FIRST,
    gap: GAP,
    paddingStart: GAP,
    paddingEnd: GAP,
    anchorTo: 'end',
    observeElementRect: (instance, cb) =>
      sizedRect(instance, (rect) => {
        if (instance.scrollElement) followOnResize.current(instance.scrollElement, 'layout')
        cb(rect)
      }),
    observeElementOffset: (instance, cb) =>
      observeElementOffset(instance, (offset, scrolling) => {
        rebasingCorrection.current = false
        cb(offset, scrolling)
      }),
    scrollToFn: (offset, options, instance) => {
      const el = instance.scrollElement
      if (!el) return
      if (readerMoved(el)) rebasingCorrection.current = true
      if (rebasingCorrection.current) {
        // Each adjustment is a delta. The virtualiser has already folded earlier deltas into
        // its cached offset, but that offset does not include the reader's unreported scroll.
        if (options.adjustments === undefined) return
        offset = el.scrollTop
      }
      elementScroll(offset, options, instance)
      recordPosition(el)
    },
    measureElement: sizedRow,
    initialRect: { width: 0, height: screenHeight() },
    initialOffset: (v) => (atEnd ? Math.max(0, v.getTotalSize() - screenHeight()) : 0),
  })

  useLayoutEffect(() => {
    if (scroller.current) followEnd(scroller.current, 'layout')
  })

  useImperativeHandle(
    handle,
    () => ({
      scrollToIndex: (index, align = 'center') => {
        const el = scroller.current
        if (el) recordPosition(el)
        rebasingCorrection.current = false
        stopFollowing()
        virtualizer.scrollToIndex(index, { align })
      },
      followEnd: (beforeScroll) => scroller.current !== null && followEnd(scroller.current, 'content', beforeScroll),
      scrollToEnd: () => {
        if (scroller.current) scrollToEnd(scroller.current)
      },
    }),
    [virtualizer, scroller, stopFollowing, recordPosition, followEnd, scrollToEnd],
  )

  return (
    <div className="relative w-full shrink-0" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((row) => (
        <div
          key={row.key}
          data-index={row.index}
          ref={virtualizer.measureElement}
          className="absolute top-0 left-0 w-full"
          style={{ transform: `translateY(${row.start}px)` }}
        >
          {render(row.index)}
        </div>
      ))}
    </div>
  )
}

/** False until the page is first idle after mounting (or a moment has passed). */
function useIdle() {
  const [idle, setIdle] = useState(false)
  useEffect(() => {
    if (typeof requestIdleCallback === 'function') {
      const id = requestIdleCallback(() => setIdle(true), { timeout: 1000 })
      return () => cancelIdleCallback(id)
    }
    const timer = setTimeout(() => setIdle(true), 300)
    return () => clearTimeout(timer)
  }, [])
  return idle
}

const screenHeight = () => (typeof window === 'undefined' ? 800 : window.innerHeight)

/** The scroller's size, as the virtualiser reads it; a scroller with no height yet (not laid out, hidden)
 *  taken as a screen's, so its rows are there once it shows (and in a test's document, which lays nothing
 *  out). */
function sizedRect(instance: Virtualizer<HTMLElement, Element>, cb: (rect: { width: number; height: number }) => void) {
  return observeElementRect(instance, (rect) => cb(rect.height ? rect : { width: rect.width, height: screenHeight() }))
}

/** A row's height as drawn; one with none (its scroller hidden, not laid out) keeps its guess, so the
 *  list does not collapse and then jump when it shows. */
function sizedRow(el: Element, entry: ResizeObserverEntry | undefined, instance: Virtualizer<HTMLElement, Element>) {
  return measureElement(el, entry, instance) || instance.options.estimateSize(instance.indexFromElement(el))
}

/** The first and last row (`data-index`) a selection inside `scroller` covers, while there is one. */
function useSelectedRows(scroller: RefObject<HTMLElement | null>): [number, number] | null {
  const [rows, setRows] = useState<[number, number] | null>(null)
  useEffect(() => {
    const indexOf = (node: Node) => {
      const el = node instanceof Element ? node : node.parentElement
      const row = el?.closest<HTMLElement>('[data-index]')
      return row && scroller.current?.contains(row) ? Number(row.dataset.index) : null
    }
    const update = () => {
      const s = document.getSelection()
      let next: [number, number] | null = null
      if (s && !s.isCollapsed && s.rangeCount) {
        const range = s.getRangeAt(0)
        const a = indexOf(range.startContainer)
        const b = indexOf(range.endContainer)
        if (a !== null || b !== null) next = [a ?? b!, b ?? a!]
      }
      setRows((was) => (was?.[0] === next?.[0] && was?.[1] === next?.[1] ? was : next))
    }
    document.addEventListener('selectionchange', update)
    return () => document.removeEventListener('selectionchange', update)
  }, [scroller])
  return rows
}
