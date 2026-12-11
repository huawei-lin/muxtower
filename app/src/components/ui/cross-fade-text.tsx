import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { cn } from '@/lib/cn'
import { ink } from './intents'
import { PRESENCE_MS } from './presence'

const IN_MS = 220
const OUT_MS = 160

/**
 * Words that cross-fade when they change: the new ones fade in where they belong (and take the width), the
 * old ones fade out over them from the opacity they had, out of the flow, so the width only ever follows the
 * new words. A change mid-fade carries on from where it is. Truncates with an ellipsis when room is short.
 */
/** `strong`: in the page's normal ink rather than the colour around it (what was just heard, for a moment). */
export function CrossFadeText({ text, strong = false }: { text: string; strong?: boolean }) {
  const [gone, setGone] = useState<{ id: number; text: string; from: number }[]>([])
  const shown = useRef(text)
  const current = useRef<HTMLSpanElement>(null)
  const ids = useRef(0)
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>())

  useLayoutEffect(() => {
    if (shown.current === text) return
    const was = shown.current
    shown.current = text
    const el = current.current
    if (!el || typeof el.animate !== 'function') return
    const from = getComputedStyle(el).opacity || '1'
    el.getAnimations().forEach((a) => a.cancel())
    el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: IN_MS, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' })
    const id = ++ids.current
    setGone((g) => [...g.slice(-1), { id, text: was, from: Number(from) }]) // at most two fading at once
    timers.current.add(setTimeout(() => setGone((g) => g.filter((x) => x.id !== id)), PRESENCE_MS))
  }, [text])
  useEffect(() => {
    const pending = timers.current
    return () => pending.forEach(clearTimeout)
  }, [])

  return (
    <span className={cn('relative min-w-0', strong && ink.normal)}>
      <span ref={current} className="block truncate">
        {text}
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
