import { useEffect, useRef } from 'react'
import { matches, overlayOpen, PROMPT_ARM_MS, typedInto } from '@/lib/shortcuts'

/** Where a docked prompt is (`PromptSheet` in the session page): its number keys work from inside it. */
export const PROMPT_SHEET_ATTR = 'data-prompt-sheet'

/** Whether a key press may pick a prompt's option: from the page itself (nothing focused) or from inside the
 *  prompt, never from a field, the terminal, or anything else that has the focus (a list row, a menu). */
function forThePrompt(target: EventTarget | null): boolean {
  if (typedInto(target)) return false
  if (target === document.body || target === document.documentElement || target === null) return true
  return target instanceof Element && target.closest(`[${PROMPT_SHEET_ATTR}]`) !== null
}

/**
 * The digits 1–9 pick a waiting prompt's option (`promptPick` in `lib/shortcuts.ts`), while `enabled`: `pick`
 * gets its index (0 for "1"), only for one of the first `count`. Never while a dialog, sheet or menu is open,
 * nor while typing, nor in its first `PROMPT_ARM_MS` (from when it is enabled: its first paint). Arrow keys (← →)
 * go to `step` when given (a form's tabs), with the same guard.
 */
export function usePickByNumber(count: number, pick: (index: number) => void, enabled: boolean, step?: (by: -1 | 1) => void) {
  const latest = useRef({ count, pick, step })
  useEffect(() => {
    latest.current = { count, pick, step }
  })
  useEffect(() => {
    if (!enabled) return
    const armedAt = performance.now() + PROMPT_ARM_MS
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.repeat || overlayOpen() || !forThePrompt(e.target)) return
      if (performance.now() < armedAt) return
      const { count, pick, step } = latest.current
      if (step && (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
        e.preventDefault()
        return step(e.key === 'ArrowLeft' ? -1 : 1)
      }
      if (!matches('promptPick', e)) return
      const index = Number(e.key) - 1
      if (index < 0 || index >= count) return
      e.preventDefault()
      pick(index)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled])
}
