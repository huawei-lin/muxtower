import { vi } from 'vitest'
import { PROMPT_ARM_MS } from '@/lib/shortcuts'

/** A prompt shown long enough for its digits (`PROMPT_ARM_MS`): the clock moved on from now. Undone by
 *  `vi.restoreAllMocks()`. */
export function promptArmed() {
  const at = performance.now() + PROMPT_ARM_MS
  vi.spyOn(performance, 'now').mockReturnValue(at)
}
