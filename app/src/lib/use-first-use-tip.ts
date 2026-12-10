import { useCallback, useState } from 'react'

const PREFIX = 'muxtower.tip.'

function seen(name: string) {
  try {
    return !!localStorage.getItem(PREFIX + name)
  } catch {
    return false // storage blocked: shown again next time
  }
}

/** A tip shown once on this device, the first time what it is about shows, until it is dismissed (`Got it`):
 *  whether it shows now, and its dismiss. */
export function useFirstUseTip(name: string): [boolean, () => void] {
  const [shown, setShown] = useState(() => !seen(name))
  const dismiss = useCallback(() => {
    setShown(false)
    try {
      localStorage.setItem(PREFIX + name, '1')
    } catch {
      // storage blocked: shown again next time
    }
  }, [name])
  return [shown, dismiss]
}
