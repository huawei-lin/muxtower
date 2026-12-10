import type { ControlSize } from '@/components/ui/button'
import { TOUCH_QUERY, useMediaQuery } from './use-media-query'

/** The control size for the main pointer, where size follows it (app/AGENTS.md › Spacing): `md` (40 px) for a
 *  finger, `sm` with a mouse. The one place that rule is written. */
export function useControlSize(): ControlSize {
  return useMediaQuery(TOUCH_QUERY) ? 'md' : 'sm'
}
