import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { cn } from '@/lib/cn'
import { ink } from './intents'
import { onFontsLoaded } from '@/lib/fonts'
import { PRESENCE_MS } from './presence'

// The old words mostly gone before the new ones show: never two words legible over each other.
const IN_MS = 200
const IN_DELAY_MS = 70
const OUT_MS = 120

/** The box a `CrossFadeText` inside it measures its room in, given by that box (a toolbar chip): null until
 *  it is in the page; none (undefined) where no box gives one. */
export const FitWithin = createContext<HTMLElement | null | undefined>(undefined)

/**
 * Words that cross-fade when they change: the new ones fade in where they belong (and take the width), the
 * old ones fade out over them from the opacity they had, out of the flow (so the width only ever follows the
 * new words) and clipped to its box (never over what is beside it). A change mid-fade carries on from where it
 * is. Truncates with an ellipsis when room is short.
 *
 * `short`: shown instead (no ellipsis) when the whole of `text` would not fit, and nothing when even `short`
 * would not (what it says is then left to the icon beside it and the control's name), the words' room given
 * back so the chip shrinks. Measured, never by a width breakpoint: while words show, the box asks for the whole
 * text's width (an invisible copy of it in the flow), so it is as wide as the row lets it be; its room is that
 * width plus what the toolbar row leaves free; a text fits when its own width (measured out of the flow) does.
 * Decided once the chip around it has stopped changing width, so the words do not flip while it eases.
 *
 * `strong`: in the page's normal ink rather than the colour around it (what was just heard, for a moment).
 */
export function CrossFadeText({
  text,
  short,
  strong = false,
  within,
}: {
  text: string
  short?: string
  strong?: boolean
  /** What its room is measured in: its own width as that box lets it be, plus what the box's row (its parent)
   *  leaves free; the box's width transition is waited out. By default the box around it that says so
   *  (`FitWithin`: a toolbar chip). An element, not a ref: an ancestor's ref is set only after this has been
   *  laid out, so the box comes as state (a callback ref): null until then, and it is measured once it has. */
  within?: HTMLElement | null
}) {
  const around = useContext(FitWithin)
  const [gone, setGone] = useState<{ id: number; text: string; from: number }[]>([])
  const [room, setRoom] = useState<'whole' | 'short' | 'none'>('whole')
  const words = !short || room === 'whole' ? text : room === 'short' ? short : ''
  const shown = useRef(words)
  const box = useRef<HTMLSpanElement>(null)
  const sizer = useRef<HTMLSpanElement>(null) // the whole text, out of the flow: its width
  const shortSizer = useRef<HTMLSpanElement>(null)
  const current = useRef<HTMLSpanElement>(null)
  const ids = useRef(0)
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>())

  // Whether the whole text fits, checked when the box, the row or the text changes, or a web font arrives, after
  // the chip's width has settled. Widths are layout widths: a chip scaling in (0.96) is measured at its own size.
  useLayoutEffect(() => {
    const el = box.current
    const whole = sizer.current
    const brief = shortSizer.current
    const container = within !== undefined ? within : around
    if (!short || !el || !whole || !brief || container === null) return
    let frame = 0
    // Its width transition over (ended, or cancelled by a new one): measured then. Both listeners are taken off
    // together; another of its transitions (opacity…), or one of something inside it bubbling up, is not the
    // one waited for.
    let settling: Element | null = null
    const settled = (event: Event) => {
      if (event.target !== settling || (event as TransitionEvent).propertyName !== 'width') return
      stopWaiting()
      measure()
    }
    const stopWaiting = () => {
      settling?.removeEventListener('transitionend', settled)
      settling?.removeEventListener('transitioncancel', settled)
      settling = null
    }
    const measure = () => {
      cancelAnimationFrame(frame)
      const easing = container
        ?.getAnimations?.()
        .some((a) => (a as CSSTransition).transitionProperty === 'width' && a.playState === 'running')
      if (container && easing) {
        if (settling) return // already waiting for it
        settling = container
        container.addEventListener('transitionend', settled)
        container.addEventListener('transitioncancel', settled)
        return
      }
      // Its room: its own width (as wide as the row lets it be) and what the container's row leaves free.
      const row = container?.parentElement
      let free = 0
      if (row) {
        const shown = [...row.children].filter((c) => c.getClientRects().length)
        const gap = parseFloat(getComputedStyle(row).columnGap) || 0
        free = row.clientWidth - shown.reduce((sum, c) => sum + layoutWidth(c), 0) - gap * (shown.length - 1)
      }
      const space = el.clientWidth + Math.max(0, free)
      const fits = (copy: HTMLElement) => copy.scrollWidth <= space + 0.5
      setRoom(fits(whole) ? 'whole' : fits(brief) ? 'short' : 'none')
    }
    measure()
    const watch =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            cancelAnimationFrame(frame)
            frame = requestAnimationFrame(measure)
          })
    watch?.observe(el)
    const row = container?.parentElement
    if (row) watch?.observe(row) // the row's own width changing (a phone turned)
    // The web font arriving: the words' own widths change (first measured in the fallback), not the boxes'.
    const stopFonts = onFontsLoaded(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    })
    return () => {
      cancelAnimationFrame(frame)
      watch?.disconnect()
      stopWaiting()
      stopFonts()
    }
  }, [text, short, within, around])

  useLayoutEffect(() => {
    if (shown.current === words) return
    const was = shown.current
    shown.current = words
    const el = current.current
    if (!el || typeof el.animate !== 'function') return
    const from = getComputedStyle(el).opacity || '1'
    el.getAnimations().forEach((a) => a.cancel())
    el.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: IN_MS,
      delay: IN_DELAY_MS,
      fill: 'backwards',
      easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
    })
    const id = ++ids.current
    setGone((g) => [...g.slice(-1), { id, text: was, from: Number(from) }]) // at most two fading at once
    timers.current.add(setTimeout(() => setGone((g) => g.filter((x) => x.id !== id)), PRESENCE_MS))
  }, [words])
  useEffect(() => {
    const pending = timers.current
    return () => pending.forEach(clearTimeout)
  }, [])

  return (
    <span ref={box} className={cn('relative min-w-0 overflow-hidden', strong && ink.normal)}>
      {short ? (
        <>
          {/* The room asked for while words show: the whole text's width, in the flow. */}
          {room !== 'none' ? (
            <span aria-hidden className="invisible block h-0 overflow-hidden whitespace-nowrap">
              {text}
            </span>
          ) : null}
          <span ref={sizer} aria-hidden data-sizer="whole" className="invisible absolute top-0 left-0 whitespace-nowrap">
            {text}
          </span>
          <span ref={shortSizer} aria-hidden data-sizer="short" className="invisible absolute top-0 left-0 whitespace-nowrap">
            {short}
          </span>
        </>
      ) : null}
      <span ref={current} data-words="" className="block truncate">
        {words}
      </span>
      {gone.map((g) => (
        <Leaving key={g.id} text={g.text} from={g.from} />
      ))}
    </span>
  )
}

/** A box's width as laid out, before any transform or `scale` (a chip at 0.96 while it comes in): its used
 *  width, unrounded; `offsetWidth` where none is computed. */
function layoutWidth(el: Element) {
  const width = parseFloat(getComputedStyle(el).width)
  return Number.isFinite(width) ? width : el instanceof HTMLElement ? el.offsetWidth : 0
}

/** Old words fading out from the opacity they had, once laid out. */
function Leaving({ text, from }: { text: string; from: number }) {
  const ref = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || typeof el.animate !== 'function') return
    el.animate([{ opacity: from }, { opacity: 0 }], { duration: OUT_MS, easing: 'ease-out', fill: 'forwards' })
  }, [from])
  return (
    <span ref={ref} aria-hidden className="pointer-events-none absolute inset-y-0 left-0 flex items-center whitespace-nowrap">
      {text}
    </span>
  )
}
