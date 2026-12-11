import { useEffect, useState } from 'react'

/** `on`, and still true for `ms` after it turns false: what is leaving stays mounted while it animates out. */
export function useLingering(on: boolean, ms: number): boolean {
  const [kept, setKept] = useState(on)
  if (on && !kept) setKept(true)
  useEffect(() => {
    if (on) return
    const timer = setTimeout(() => setKept(false), ms)
    return () => clearTimeout(timer)
  }, [on, ms])
  return on || kept
}
