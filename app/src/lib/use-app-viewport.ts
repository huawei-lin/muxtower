import { useEffect } from 'react'

export interface ViewportMetrics {
  height: number
  top: number
}

const ZOOM_EPSILON = 0.02
const SETTLE_DELAYS_MS = [120, 350] as const

/** Reads the live visual viewport bounds at 1x scale, or `'zoomed'` while pinch-zoomed so zooming in does
 *  not crush the app shell. Returns `null` when `visualViewport` is absent or reports a non-positive height. */
export function readViewportMetrics(win: Window): ViewportMetrics | 'zoomed' | null {
  const vv = win.visualViewport
  if (!vv) return null
  if (typeof vv.scale === 'number' && Math.abs(vv.scale - 1) > ZOOM_EPSILON) return 'zoomed'
  const height = Math.round(vv.height)
  if (!(height > 0)) return null
  const top = Math.max(0, Math.round(vv.offsetTop))
  return { height, top }
}

/**
 * Pins the app shell (`--app-height`, `--app-top`) to the live `visualViewport` so iOS Safari and
 * standalone PWAs cannot leave `100dvh` taller than the screen or offset after keyboard transitions,
 * horizontal swipes, or resuming from background (which clips the bottom composer and makes the bottom
 * of the conversation unreachable).
 */
export function useAppViewport(): void {
  useEffect(() => {
    const root = document.documentElement
    const timers: ReturnType<typeof setTimeout>[] = []

    const clearTimers = () => {
      while (timers.length) clearTimeout(timers.pop())
    }

    const sync = () => {
      const metrics = readViewportMetrics(window)
      if (!metrics || metrics === 'zoomed') return
      root.style.setProperty('--app-height', `${metrics.height}px`)
      root.style.setProperty('--app-top', `${metrics.top}px`)
      if (metrics.top === 0 && (window.scrollY !== 0 || window.scrollX !== 0)) {
        try {
          window.scrollTo(0, 0)
        } catch {
          // jsdom / restricted environments
        }
      }
    }

    const syncSettled = () => {
      sync()
      clearTimers()
      for (const delay of SETTLE_DELAYS_MS) timers.push(setTimeout(sync, delay))
    }

    const onVisibility = () => {
      if (document.visibilityState === 'visible') syncSettled()
    }

    sync()
    const vv = window.visualViewport
    vv?.addEventListener('resize', sync)
    vv?.addEventListener('scroll', sync)
    window.addEventListener('resize', sync)
    window.addEventListener('orientationchange', syncSettled)
    window.addEventListener('pageshow', syncSettled)
    document.addEventListener('visibilitychange', onVisibility)
    document.addEventListener('focusout', syncSettled)

    return () => {
      clearTimers()
      vv?.removeEventListener('resize', sync)
      vv?.removeEventListener('scroll', sync)
      window.removeEventListener('resize', sync)
      window.removeEventListener('orientationchange', syncSettled)
      window.removeEventListener('pageshow', syncSettled)
      document.removeEventListener('visibilitychange', onVisibility)
      document.removeEventListener('focusout', syncSettled)
      root.style.removeProperty('--app-height')
      root.style.removeProperty('--app-top')
    }
  }, [])
}
