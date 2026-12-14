import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { prefersStill } from './island'

/** How long a landed-on row stays ringed. */
export const LANDING_MS = 1500

/** The ring a landed-on row or group wears while `data-focused` is on it (`land`). */
export const landingRing =
  'transition-shadow duration-300 data-[focused]:ring-2 data-[focused]:ring-accent data-[focused]:ring-inset motion-reduce:transition-none'

const FOCUSABLE =
  'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'

/**
 * Lands on the element whose `data-setting` is `target`: scrolled into the middle of the view (at once under
 * reduced motion), ringed (`data-focused`) for `LANDING_MS`, and the keyboard's focus moved to its first control
 * (none: to the element itself), without scrolling again. False when there is no such element (yet).
 */
export function land(target: string): boolean {
  const element = document.querySelector<HTMLElement>(`[data-setting="${CSS.escape(target)}"]`)
  if (!element) return false
  element.scrollIntoView?.({ block: 'center', behavior: prefersStill() ? 'auto' : 'smooth' })
  element.setAttribute('data-focused', '')
  setTimeout(() => element.removeAttribute('data-focused'), LANDING_MS)
  const control = element.querySelector<HTMLElement>(FOCUSABLE)
  if (control) control.focus({ preventScroll: true })
  else {
    element.tabIndex = -1
    element.focus({ preventScroll: true })
  }
  return true
}

/** A block a search lands on (`land`) that is not a row or a group: named by `id`, ringed as they are. */
export function Landable({ id, children }: { id: string; children: ReactNode }) {
  return (
    <div data-setting={id} className={cn('rounded-md', landingRing)}>
      {children}
    </div>
  )
}
