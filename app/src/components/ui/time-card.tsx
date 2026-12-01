import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react'

/** The space between a conversation's rows (`VirtualRows`' gap): the time fits in it, on no text. */
const GAP = 12
/** What a tap is meant for when it lands on it, not the message's time. */
const OWN_TAP = 'a, button, input, textarea, select, summary, img, video, [role="button"], [role="link"]'

interface Shown {
  row: HTMLElement
  at: string
  /** Where its message is in the scroller's content (px from its top and left, its width and height). */
  place: { top: number; left: number; width: number; height: number }
  /** The scroller's scrollTop when placed. */
  scrollTop: number
  /** In the gap below it: the one above is out of view. */
  below: boolean
}

/** Where `row` is in `box`'s content, read from the boxes on screen (it may sit in a positioned row of a
 *  virtualised list: its offsets would be that row's, not the scroller's). */
function placeIn(box: HTMLElement, row: HTMLElement): Shown['place'] {
  const [r, b] = [row.getBoundingClientRect(), box.getBoundingClientRect()]
  return {
    top: r.top - b.top - box.clientTop + box.scrollTop,
    left: r.left - b.left - box.clientLeft + box.scrollLeft,
    width: r.width,
    height: r.height,
  }
}

/** `row`'s time, placed in `box`: in the gap above it, unless that gap is out of view (the first message at
 *  the top, a long message's start scrolled up) and the one below is in view. */
function shownAt(box: HTMLElement, row: HTMLElement): Shown {
  const place = placeIn(box, row)
  const view = { top: box.scrollTop, bottom: box.scrollTop + box.clientHeight }
  const below = place.top - GAP < view.top && place.top + place.height + GAP <= view.bottom
  return { row, at: row.dataset.time ?? '', place, scrollTop: box.scrollTop, below }
}

/**
 * A message's whole time, on a click or a tap on the message (not on its links, buttons or media, nor one
 * that ends a selection): one quiet line in the gap just above it (below it when that gap is out of view),
 * over the page, so nothing moves and no text is covered. Clicked again, Escape, a press elsewhere or a
 * scroll put it away. No hover: a resting mouse shows nothing.
 * Messages mark themselves (`data-time`: their ISO time; `data-time-side="end"`: drawn at the right, the
 * card aligned there). Listens on `scroller` alone, not per message, and makes the card's text (`describe`)
 * only once shown. `scroller` must be positioned (`relative`): the card is placed in its content, where its
 * message is on screen.
 */
export function TimeCard({ scroller, describe }: { scroller: RefObject<HTMLElement | null>; describe: (at: string) => string }) {
  const [shown, setShown] = useState<Shown | null>(null)
  const current = useRef<Shown | null>(null)
  useLayoutEffect(() => {
    current.current = shown
  }, [shown])
  const id = useId()

  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const rowOf = (target: EventTarget | null) => {
      const row = target instanceof Element ? target.closest<HTMLElement>('[data-time]') : null
      return row && el.contains(row) ? row : null
    }
    const hide = () => setShown(null)
    const click = (e: MouseEvent) => {
      const target = e.target instanceof Element ? e.target : null
      if (e.detail > 1) return hide() // a double or triple click selects words
      if (target?.closest(OWN_TAP) || !document.getSelection()?.isCollapsed) return
      const row = rowOf(target)
      if (!row) return
      if (current.current?.row === row) hide()
      else setShown(shownAt(el, row))
    }
    // A scroll puts it away once its message moves on screen; the list keeping its rows in place as they
    // are measured (scrollTop changed, nothing moved) only places it again.
    const scroll = () => {
      const now = current.current
      if (!now) return
      const next = shownAt(el, now.row)
      if (Math.abs(next.place.top - next.scrollTop - (now.place.top - now.scrollTop)) > 2) hide()
      else if (next.place.top !== now.place.top) setShown(next)
    }
    el.addEventListener('click', click)
    el.addEventListener('scroll', scroll, { passive: true })
    return () => {
      el.removeEventListener('click', click)
      el.removeEventListener('scroll', scroll)
    }
  }, [scroller])

  // Shown: put away by Escape or a press anywhere but its message; described to a screen reader by it.
  useEffect(() => {
    if (!shown) return
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setShown(null)
    const press = (e: PointerEvent) => !(e.target instanceof Node && shown.row.contains(e.target)) && setShown(null)
    document.addEventListener('keydown', key)
    document.addEventListener('pointerdown', press, true)
    shown.row.setAttribute('aria-describedby', id)
    return () => {
      document.removeEventListener('keydown', key)
      document.removeEventListener('pointerdown', press, true)
      shown.row.removeAttribute('aria-describedby')
    }
  }, [shown, id])

  if (!shown || !shown.row.isConnected) return null
  const { top, left, width, height } = shown.place
  const below = shown.below
  const end = shown.row.dataset.timeSide === 'end'
  return (
    <span
      id={id}
      role="tooltip"
      data-time-card
      className="pointer-events-none absolute z-10 text-xs leading-3 whitespace-nowrap text-fg-muted tabular-nums"
      style={{
        top: below ? top + height : top - GAP,
        ...(end ? { right: `calc(100% - ${left + width}px)` } : { left }),
      }}
    >
      <time dateTime={shown.at}>{describe(shown.at)}</time>
    </span>
  )
}
