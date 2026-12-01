import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react'

/** How long a mouse rests on a message before its time shows. */
const HOVER_MS = 350
/** What a tap is meant for when it lands on it, not the message's time. */
const OWN_TAP = 'a, button, input, textarea, select, summary, img, video, [role="button"], [role="link"]'

interface Shown {
  row: HTMLElement
  at: string
  by: 'hover' | 'tap'
  /** Where its message is in the scroller's content (px from its top and left, its width and height). */
  place: { top: number; left: number; width: number; height: number }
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

/**
 * A message's whole time, in a small card just above it, over the page (nothing moves): on a mouse's rest
 * on the message, or a tap on it (a phone); Escape, a tap elsewhere or the mouse leaving put it away.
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
    let timer: ReturnType<typeof setTimeout> | undefined
    let pointer = '' // what pressed last: a click's own pointerType is not in every browser
    const down = (e: PointerEvent) => (pointer = e.pointerType)
    const rowOf = (target: EventTarget | null) => {
      const row = target instanceof Element ? target.closest<HTMLElement>('[data-time]') : null
      return row && el.contains(row) ? row : null
    }
    const show = (row: HTMLElement, by: Shown['by']) => setShown({ row, at: row.dataset.time ?? '', by, place: placeIn(el, row) })
    const hide = () => setShown(null)
    const over = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse') return
      const row = rowOf(e.target)
      const now = current.current
      if (now?.by === 'tap' || (now && row === now.row)) return
      clearTimeout(timer)
      if (now) hide()
      if (row) timer = setTimeout(() => show(row, 'hover'), HOVER_MS)
    }
    const leave = () => {
      clearTimeout(timer)
      if (current.current?.by === 'hover') hide()
    }
    const click = (e: MouseEvent) => {
      if (pointer === 'mouse') return // a mouse has hover
      const target = e.target instanceof Element ? e.target : null
      if (target?.closest(OWN_TAP) || !document.getSelection()?.isCollapsed) return
      const row = rowOf(target)
      if (!row) return
      if (current.current?.row === row) hide()
      else show(row, 'tap')
    }
    el.addEventListener('pointerdown', down)
    el.addEventListener('pointerover', over)
    el.addEventListener('pointerleave', leave)
    el.addEventListener('click', click)
    return () => {
      clearTimeout(timer)
      el.removeEventListener('pointerdown', down)
      el.removeEventListener('pointerover', over)
      el.removeEventListener('pointerleave', leave)
      el.removeEventListener('click', click)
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
  const end = shown.row.dataset.timeSide === 'end'
  const below = top < 40 // no room above the first message: under it
  return (
    <span
      id={id}
      role="tooltip"
      data-time-card
      className="pointer-events-none absolute z-10 rounded-md border border-border bg-surface px-2 py-1 text-xs whitespace-nowrap text-fg tabular-nums shadow-card"
      style={{
        top: below ? top + height + 4 : top,
        transform: below ? undefined : 'translateY(calc(-100% - 4px))',
        ...(end ? { right: `calc(100% - ${left + width}px)` } : { left }),
      }}
    >
      <time dateTime={shown.at}>{describe(shown.at)}</time>
    </span>
  )
}
