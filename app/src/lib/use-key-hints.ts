import { useSyncExternalStore } from 'react'
import { typedInto } from './shortcuts'
import { FINE_POINTER_QUERY, useMediaQuery } from './use-media-query'

// A key pressed outside any text field: a keyboard of its own is there (a phone's on-screen keyboard only
// comes up for a field). Kept for the page's life, as a keyboard rarely leaves mid-session.
let keyboardSeen = false
const listeners = new Set<() => void>()
if (typeof document !== 'undefined')
  document.addEventListener(
    'keydown',
    (e) => {
      if (keyboardSeen || e.isComposing || e.key === 'Unidentified' || typedInto(e.target)) return
      keyboardSeen = true
      listeners.forEach((l) => l())
    },
    true,
  )

const subscribe = (onChange: () => void) => {
  listeners.add(onChange)
  return () => void listeners.delete(onChange)
}
const seen = () => keyboardSeen
const notSeen = () => false

/** @internal tests: as if no key had been pressed yet. */
export function forgetKeyboard() {
  keyboardSeen = false
  listeners.forEach((l) => l())
}

/** Whether to show keyboard hints on buttons ("↵", "⌘↵"): a mouse or trackpad is there, or a key was pressed
 *  outside a text field. A touch-only device shows none. */
export function useKeyHints(): boolean {
  const fine = useMediaQuery(FINE_POINTER_QUERY)
  return useSyncExternalStore(subscribe, seen, notSeen) || fine
}
