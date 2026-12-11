import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { cn } from '@/lib/cn'
import { ink } from './intents'
import { PRESENCE_MS } from './presence'

// The old words mostly gone before the new ones show: never two words legible over each other.
const IN_MS = 200
const IN_DELAY_MS = 70
const OUT_MS = 120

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
export function CrossFadeText({ text, short, strong = false }: { text: string; short?: string; strong?: boolean }) {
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

  // Whether the whole text fits, checked when the box or the text changes, after the chip's width has settled.
  useLayoutEffect(() => {
    const el = box.current
    const whole = sizer.current
    const brief = shortSizer.current
    if (!short || !el || !whole || !brief) return
    let frame = 0
    let settling: Element | null = null
    const measure = () => {
      cancelAnimationFrame(frame)
      const chip = el.closest('[data-toolbar-control]')
      const easing = chip?.getAnimations?.().some((a) => (a as CSSTransition).transitionProperty === 'width' && a.playState === 'running')
      if (chip && easing) {
        settling = chip
        chip.addEventListener('transitionend', measure, { once: true })
        return
      }
      // Its room: its own width (as wide as the row lets it be) and what the toolbar row leaves free.
      const row = chip?.parentElement
      let free = 0
      if (row) {
        const shown = [...row.children].filter((c) => c.getClientRects().length)
        const gap = parseFloat(getComputedStyle(row).columnGap) || 0
        free = row.clientWidth - shown.reduce((sum, c) => sum + c.getBoundingClientRect().width, 0) - gap * (shown.length - 1)
      }
      const space = el.clientWidth + Math.max(0, free)
      const fits = (copy: HTMLElement) => copy.scrollWidth <= space + 0.5
      setRoom(fits(whole) ? 'whole' : fits(brief) ? 'short' : 'none')
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const watch = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    })
    watch.observe(el)
    const row = el.closest('[data-toolbar-control]')?.parentElement
    if (row) watch.observe(row) // the row's own width changing (a phone turned)
    return () => {
      cancelAnimationFrame(frame)
      watch.disconnect()
      settling?.removeEventListener('transitionend', measure)
    }
  }, [text, short])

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
