import { useEffect, useLayoutEffect, type RefObject } from 'react'
import { useListMemory } from '../store'

const SAVE_DELAY_MS = 150

/** Keeps a scroll container's position per `key` (e.g. the list's query): leaving and coming back,
 *  or hiding and showing the pane (phones), lands where the reader was. `ready`: content is there. */
export function useScrollMemory(ref: RefObject<HTMLElement | null>, key: string, active: boolean, ready: boolean) {
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || !active || !ready) return
    const saved = useListMemory.getState().positions[key] ?? 0
    if (el.scrollTop !== saved) el.scrollTop = saved
  }, [ref, key, active, ready])

  useEffect(() => {
    const el = ref.current
    if (!el || !active) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let dirty = false
    const flush = () => {
      clearTimeout(timer)
      timer = undefined
      if (!dirty) return
      dirty = false
      const top = el.scrollTop
      if (useListMemory.getState().positions[key] === top) return
      useListMemory.setState((s) => ({ positions: { ...s.positions, [key]: top } }))
    }
    const save = () => {
      dirty = true
      clearTimeout(timer)
      timer = setTimeout(flush, SAVE_DELAY_MS)
    }
    el.addEventListener('scroll', save, { passive: true })
    return () => {
      el.removeEventListener('scroll', save)
      flush()
    }
  }, [ref, key, active])
}
