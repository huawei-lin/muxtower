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
  useReducer,
  useRef,
  useState,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react'
import { pruneMeasured, ROW_GAP as GAP, rowsAround } from './row-anchor'
import { useScrollFollow } from './use-scroll-follow'

/** Rows drawn beyond the visible ones, each way: a short scroll or a find in page near the view lands on
 *  drawn rows. Only one at first: the list shows sooner, and the rest come once the page is idle. */
const OVERSCAN = 8
const OVERSCAN_FIRST = 1
/** Times a jump's rows may grow (their measured sizes leaving part of the view unmeasured) before it is
 *  written anyway. */
const JUMP_ROUNDS = 4
/** Frames a jump waits for its rows to be measured before it is written anyway, at the sizes then known
 *  (rows that never measure must not hold it). */
export const JUMP_FRAMES = 10
/** A list this short is drawn whole: everything in the page, as without a virtualiser. */
export const WHOLE_UNDER = 40

/** What a list's owner can ask of it. */
export interface VirtualRowsHandle {
  /** Brings a row into view: once it and the rows it lands among are drawn and measured (off screen, at
   *  first), written once at their real sizes. `offset` adds a pixel shift when `align === 'start'`. */
  scrollToIndex: (index: number, align?: 'start' | 'center' | 'end', offset?: number) => void
  followEnd: (beforeScroll?: () => void) => boolean
  scrollToEnd: () => void
}

/**
 * A long list in a scroller, drawn only where it is seen (TanStack Virtual): the rows in view and `OVERSCAN`
 * each way (one, until the page is first idle); each one measured as drawn, so rows of any height (Markdown,
 * pictures loading) take their real place, and a row changing height above the view, or at the end while
 * the view is there (`anchorTo: 'end'`), moves nothing on screen. Rows a selection covers stay drawn while it
 * lasts (copying, the selection's handles and `useHoldSelection` need them), and so do `keep`. Under
 * `WHOLE_UNDER` rows everything is drawn. A jump by code (`scrollToIndex`) waits until the rows it lands among
 * are measured, so nothing moves once it is there. `atEnd`: shown from its end at first (a conversation); `follow`:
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
  initialOffset,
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
  /** Initial scroll offset when mounting away from the end (e.g. restoring an open tab's reading position). */
  initialOffset?: number
  /** Distance from the end that still follows new content and counts as a return to the end. */
  endSlack?: number
  /** Whether the view follows the list's end now: rows measured (taller or shorter than guessed, pictures
   *  loading) keep it at the end. */
  follow?: () => boolean
  onReachEnd?: () => void
  handle?: Ref<VirtualRowsHandle>
}) {
  const selected = useSelectedRows(scroller)
  const { pinned, stopFollowing, followEnd, scrollToEnd, unreported, acknowledge } = useScrollFollow(scroller, {
    atEnd,
    endSlack,
    follow,
    onReachEnd,
  })
  // A jump by code waiting for its rows to be measured (drawn meanwhile), or landed and keeping them drawn
  // for the frame its scroll is reported in.
  const [jump, setJump] = useState<Jump | null>(null)
  const jumps = useRef(0)
  const waitingJump = useRef(false)
  waitingJump.current = !!jump && !jump.landed
  const [, recheck] = useReducer((n: number) => n + 1, 0)
  const rangeExtractor = useCallback(
    (range: Range) => {
      if (range.count < WHOLE_UNDER) return Array.from({ length: range.count }, (_, i) => i)
      const shown = new Set(defaultRangeExtractor(range))
      if (selected) for (let i = selected[0]; i <= Math.min(selected[1], range.count - 1); i++) shown.add(i)
      for (const i of keep ?? []) if (i >= 0 && i < range.count) shown.add(i)
      if (jump) for (let i = jump.rows[0]; i <= Math.min(jump.rows[1], range.count - 1); i++) shown.add(i)
      if (range.count && pinned() && follow?.()) shown.add(range.count - 1) // followed: never dropped as rows measure
      return [...shown].sort((a, b) => a - b)
    },
    [selected, keep, follow, pinned, jump],
  )

  // Start at the end (or a restored offset) before the virtualiser reads the scroller and chooses its first rows.
  const first = useRef(true)
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    if (first.current) {
      if (atEnd) scrollToEnd(el)
      else if (initialOffset !== undefined) {
        el.scrollTop = initialOffset
        acknowledge(el, 'wrote')
      }
    }
    first.current = false
    // The virtualiser anchors rows as they change height.
    const was = el.style.overflowAnchor
    el.style.overflowAnchor = 'none'
    return () => void (el.style.overflowAnchor = was)
  }, [scroller, scrollToEnd, acknowledge, atEnd, initialOffset])

  // The virtualiser subscribes once per scroller, while the follow policy can change.
  const followOnResize = useRef(followEnd)
  useLayoutEffect(() => {
    followOnResize.current = followEnd
  }, [followEnd])

  const settled = useIdle()
  // The rows measured once at least, by key (the virtualiser keeps a size only where it differs from the
  // guess, so its sizes cannot say this).
  const measuredKeys = useRef(new Set<string>())
  // Kept to the rows there are, once they are far outnumbered (after the commit, off the way to the paint).
  useEffect(() => {
    measuredKeys.current = pruneMeasured(measuredKeys.current, count, keyOf)
  }, [count, keyOf])
  // What the virtualiser's writes add since it was last told the position (see `useScrollFollow`).
  const extra = useRef(0)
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
        // Every report, not only a scroll event's: after scrolling stops, the position is read from the
        // scroller with no event. The reader's move is the virtualiser's own from now on, not to be added
        // again to its next write.
        if (instance.scrollElement) acknowledge(instance.scrollElement, 'told')
        extra.current = 0
        cb(offset, scrolling)
      }),
    scrollToFn: (offset, options, instance) => {
      const el = instance.scrollElement
      if (!el) return
      // The virtualiser's target includes its corrections since the last reported offset, but
      // it cannot include any intervening reader scroll the browser has yet to report.
      extra.current += unreported(el)
      elementScroll(offset + extra.current, options, instance)
      acknowledge(el, 'wrote')
    },
    measureElement: (el, entry, instance) => {
      const key = instance.options.getItemKey(instance.indexFromElement(el)) as string
      // A row measured at its guess changes no size, so nothing renders: a waiting jump looks again.
      if (!measuredKeys.current.has(key) && waitingJump.current) recheck()
      measuredKeys.current.add(key)
      return sizedRow(el, entry, instance)
    },
    initialRect: { width: 0, height: screenHeight() },
    initialOffset: (v) => (initialOffset !== undefined ? initialOffset : atEnd ? Math.max(0, v.getTotalSize() - screenHeight()) : 0),
  })

  useLayoutEffect(() => {
    if (scroller.current) followEnd(scroller.current, 'layout')
  })

  // A jump: the rows it lands among, from their sizes as now known; written once all are measured.
  const jumpRows = useCallback(
    (index: number) =>
      rowsAround({
        index,
        count,
        sizeOf: (i) => virtualizer.itemSizeCache.get(keyOf(i)) ?? estimate(i),
        view: scroller.current?.clientHeight || screenHeight(),
        overscan: settled ? OVERSCAN : OVERSCAN_FIRST,
      }),
    [virtualizer, scroller, count, keyOf, estimate, settled],
  )
  const measured = useCallback(
    ([first, last]: [number, number]) => {
      for (let i = first; i <= last; i++) if (!measuredKeys.current.has(keyOf(i))) return false
      return true
    },
    [keyOf],
  )
  const indexOfKey = (key: string) => {
    for (let i = 0; i < count; i++) if (keyOf(i) === key) return i
    return -1
  }
  const land = useCallback(
    (index: number, align: Align, offset = 0) => {
      // An absolute target: nothing the reader did before it is to be added.
      if (scroller.current) acknowledge(scroller.current, 'told')
      extra.current = 0
      if (align === 'start' && offset !== 0) {
        const item = virtualizer.measurementsCache[index]
        if (item) {
          virtualizer.scrollToOffset(Math.max(0, item.start + offset))
          return
        }
      }
      virtualizer.scrollToIndex(index, { align })
    },
    [virtualizer, scroller, acknowledge],
  )
  // Rows drawn for a jump are measured as they mount (or by the resize observer, while scrolling): once all
  // are, it is written; measured taller or shorter, the view it lands in may reach rows not drawn yet. After
  // every render: a measurement changes none of its inputs, only the virtualiser's sizes. It sets state only
  // when the jump moves on, at most `JUMP_ROUNDS` times, when its row moves, and once to land. Its row is
  // found again by key each time: history loaded above it moves it on; gone, the jump is dropped.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    if (!jump || jump.landed) return
    const index = indexOfKey(jump.key)
    if (index < 0) return setJump(null)
    const rows = jumpRows(index)
    // Its row moved: the rows around it now.
    const wider: [number, number] = index === jump.at ? [Math.min(rows[0], jump.rows[0]), Math.max(rows[1], jump.rows[1])] : rows
    if (measured(wider) || jump.rounds >= JUMP_ROUNDS || jump.due) {
      land(index, jump.align, jump.offset)
      setJump({ ...jump, at: index, landed: true })
    } else if (index !== jump.at || wider[0] !== jump.rows[0] || wider[1] !== jump.rows[1])
      setJump({ ...jump, at: index, rows: wider, rounds: jump.rounds + (index === jump.at ? 1 : 0) })
  })
  // Waiting: after `JUMP_FRAMES` frames it is due, measured or not.
  const waiting = jump && !jump.landed ? jump.id : null
  useEffect(() => {
    if (waiting === null) return
    let frames = 0
    let frame = requestAnimationFrame(function tick() {
      if (++frames < JUMP_FRAMES) frame = requestAnimationFrame(tick)
      else setJump((j) => (j && j.id === waiting && !j.landed ? { ...j, due: true } : j))
    })
    return () => cancelAnimationFrame(frame)
  }, [waiting])
  // Landed: its scroll is reported before the next frame; then only the rows around the view stay drawn.
  useEffect(() => {
    if (!jump?.landed) return
    const frame = requestAnimationFrame(() => setJump(null))
    return () => cancelAnimationFrame(frame)
  }, [jump])

  useImperativeHandle(
    handle,
    () => ({
      scrollToIndex: (index, align = 'center', offset = 0) => {
        stopFollowing()
        if (index < 0 || index >= count) return
        const rows = jumpRows(index)
        if (count < WHOLE_UNDER || measured(rows)) land(index, align, offset)
        else setJump({ id: ++jumps.current, key: keyOf(index), at: index, align, offset, rows, rounds: 0, due: false, landed: false })
      },
      followEnd: (beforeScroll) => scroller.current !== null && followEnd(scroller.current, 'content', beforeScroll),
      scrollToEnd: () => {
        setJump(null)
        if (scroller.current) scrollToEnd(scroller.current)
      },
    }),
    [scroller, stopFollowing, followEnd, scrollToEnd, count, keyOf, jumpRows, measured, land],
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

type Align = 'start' | 'center' | 'end'
interface Jump {
  /** Which jump (a new one restarts the wait). */
  id: number
  /** Its row's key, and where that row was last found. */
  key: string
  at: number
  align: Align
  /** Extra pixel shift past the row's start (for restoring an exact scroll position). */
  offset: number
  /** The rows drawn for it, first and last. */
  rows: [number, number]
  /** Times `rows` grew. */
  rounds: number
  /** Waited `JUMP_FRAMES` frames: written at the sizes known. */
  due: boolean
  /** Written: kept drawn until its scroll is reported. */
  landed: boolean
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
