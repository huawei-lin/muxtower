import { useLayoutEffect, useRef, type RefObject } from 'react'
import { onFontsLoaded } from '@/lib/fonts'
import { layoutWidth } from './layout-width'

/** How long a toolbar control takes to come, go or change its width (`--ease-settle`). */
export const PRESENCE_MS = 280

/** Not displayed, and marked so (`data-gone`); `displayed` undoes both. */
function gone(box: HTMLElement) {
  box.style.display = 'none'
  box.dataset.gone = ''
}
function displayed(box: HTMLElement) {
  box.style.display = ''
  delete box.dataset.gone
}

const reduced = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/**
 * A box (`outer`) whose width follows its content's (`inner`'s) natural width, animated by a CSS transition,
 * so a change of what it holds (other words, controls coming or going) never makes it jump; and which comes
 * and goes (`present`) from nothing: its width from 0, fading in and scaling up from 0.96. Gone, it is not
 * displayed (no gap left in its row) and marked `data-gone`, for a rule that looks at its neighbours (a sibling
 * selector, unlike a flex gap, still sees it). A transition changed mid-way carries on from where it is. Reduced
 * motion: fades only (no scale, the width at once).
 *
 * Mounted present, it is simply there, unless `appear` (it was just asked for: Live just turned on); so a
 * page opened with it already showing does not animate it in.
 *
 * The natural width is measured with the content unclamped (`inner` is `w-max`, its `max-width` and its
 * shrinking lifted for the measure), so a label that truncates when room is short still asks for all it
 * needs; the box itself shrinks in its flex row (`min-w-0`) when there is less.
 */
export function usePresenceWidth(
  outer: RefObject<HTMLElement | null>,
  inner: RefObject<HTMLElement | null>,
  present: boolean,
  appear = false,
) {
  const was = useRef<boolean | null>(null) // `present` as last applied; null before the first
  const hide = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const eased = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  // Run when it comes or goes; what it holds is followed by observers, not by every render.
  useLayoutEffect(() => {
    const box = outer.current
    const content = inner.current
    if (!box || !content) return
    const still = reduced()
    const measure = () => {
      // Unclamped: neither its max-width nor the box's own width (it is a flex item that may shrink) holds it.
      const { maxWidth, flexShrink } = content.style
      content.style.maxWidth = 'none'
      content.style.flexShrink = '0'
      // Its laid-out width, unrounded (offsetWidth rounds: 149.08 px became 149 and "Live" read "Li…"), rounded
      // up to a whole pixel so the words are never a fraction short; layout, not drawn (no scale).
      const width = Math.ceil(layoutWidth(content))
      content.style.maxWidth = maxWidth
      content.style.flexShrink = flexShrink
      return width
    }
    /** Where it is now, at once (no transition). */
    const place = (shown: boolean) => {
      box.style.transition = 'none'
      displayed(box)
      box.style.width = shown ? `${measure()}px` : '0px'
      box.style.opacity = shown ? '1' : '0'
      box.style.scale = shown || still ? '1' : '0.96'
      void box.offsetWidth // laid out there before any transition starts
      box.style.transition = ''
    }
    const first = was.current === null
    if (present && was.current !== true) {
      clearTimeout(hide.current)
      if (first && !appear) place(true)
      else if (box.style.display === 'none' || first) place(false) // from nothing
    } else if (!present && first) {
      place(false)
      gone(box)
    } else if (!present && was.current) {
      hide.current = setTimeout(() => gone(box), PRESENCE_MS)
    }
    was.current = present
    resize(box, present ? `${measure()}px` : '0px')
    box.style.opacity = present ? '1' : '0'
    box.style.scale = present || still ? '1' : '0.96'
    if (!present) return
    // What it holds changing: words or controls coming and going (a mutation: measured at once, before the
    // frame is drawn, so the width eases from the same frame), or a child resizing on its own (a font loading;
    // written in the next frame, not inside the ResizeObserver: the box's new width resizes what it observes,
    // a label truncating, which inside the callback would be a ResizeObserver loop). Attributes are not
    // watched: the wave redraws its path every frame, and this hook's own measuring writes styles.
    let frame = 0
    const sizes =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            cancelAnimationFrame(frame)
            frame = requestAnimationFrame(() => resize(box, `${measure()}px`))
          })
    const watchChildren = () => {
      sizes?.disconnect()
      for (const child of Array.from(content.children)) sizes?.observe(child)
    }
    watchChildren()
    const changes =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => {
            watchChildren()
            resize(box, `${measure()}px`)
          })
    changes?.observe(content, { childList: true, subtree: true, characterData: true })
    // A web font arriving (the first measure was in the fallback): the words widen inside a box whose width is
    // fixed, so no child resizes and the observer above never hears of it. Measured again once it has.
    const stop = onFontsLoaded(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => resize(box, `${measure()}px`))
    })
    return () => {
      cancelAnimationFrame(frame)
      sizes?.disconnect()
      changes?.disconnect()
      stop()
    }
  }, [present, appear, outer, inner])
  /** A new width, eased to; meanwhile the box says so (`data-easing`): its words clip rather than show an
   *  ellipsis on the way (tokens.css). */
  function resize(box: HTMLElement, width: string) {
    if (box.style.width === width) return
    box.style.width = width
    box.dataset.easing = ''
    clearTimeout(eased.current)
    eased.current = setTimeout(() => delete box.dataset.easing, PRESENCE_MS)
  }
  useLayoutEffect(
    () => () => {
      clearTimeout(hide.current)
      clearTimeout(eased.current)
    },
    [],
  )
}
