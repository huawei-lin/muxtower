import { useEffect, useRef, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { WAVE_BOX, WaveMotion, targetAmplitude, wavePath, type LevelSource, type PathShape, type WaveState } from '@/lib/wave-motion'

const FRONT: PathShape = { ...WAVE_BOX, cycles: 1.25, inset: 1.5, reach: 6.5 }
const BACK: PathShape = { ...WAVE_BOX, cycles: 0.95, inset: 2.5, reach: 6.5 }
const BACK_SHARE = 0.6 // the fainter wave behind: this much of the height,
const BACK_LAG = 2.1 // this far behind in phase (radians)

const reducedQuery = () =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-reduced-motion: reduce)') : null

/**
 * A small wave (24×16) drawn by a live loudness (`source`): flat when quiet, rippling as high as the level
 * when sound comes in, its colour from the idle tone through a tint of the accent to the accent by `state`.
 * Drawn a frame at a time (requestAnimationFrame) straight into an SVG path, never through React: a render
 * happens only when `state` or `covered` changes. The loop stops once it is flat and still, while the page is
 * hidden, and when it unmounts; a new level wakes it. `cover` (an icon) shows in its place, cross-faded.
 * Reduced motion: the wave does not travel; its height still follows the level.
 *
 * SVG rather than a canvas: the path is a dozen curves, crisp at any pixel ratio without sizing a bitmap,
 * and its colour comes from the theme's tokens in CSS (`.level-wave` in tokens.css), light and dark alike.
 */
export function LevelWave({
  source,
  state,
  cover = null,
  covered = false,
  className,
}: {
  source: LevelSource
  state: WaveState
  /** Shown in the wave's place while `covered` (kept mounted, so it fades out as well as in). */
  cover?: ReactNode
  covered?: boolean
  className?: string
}) {
  const box = useRef<HTMLSpanElement>(null)
  const front = useRef<SVGPathElement>(null)
  const back = useRef<SVGPathElement>(null)
  const input = useRef({ state, covered, still: false })
  const kick = useRef<() => void>(() => {})

  useEffect(() => {
    input.current.state = state
    input.current.covered = covered
    kick.current()
  }, [state, covered])

  useEffect(() => {
    const motion = new WaveMotion()
    const reduced = reducedQuery()
    input.current.still = !!reduced?.matches
    let frame = 0
    let last = 0
    const draw = () => {
      const el = box.current
      if (!el) return
      el.style.setProperty('--wave-live', motion.live.x.toFixed(3))
      el.style.setProperty('--wave-hot', motion.hot.x.toFixed(3))
      el.style.setProperty('--wave-cover', motion.cover.x.toFixed(3))
      front.current?.setAttribute('d', wavePath(motion.amp, motion.phase, FRONT))
      back.current?.setAttribute('d', wavePath(motion.amp * BACK_SHARE, motion.phase - BACK_LAG, BACK))
    }
    const tick = (now: number) => {
      const done = motion.step(last ? now - last : 16, { level: source.read(now), ...input.current })
      last = now
      draw()
      frame = done ? 0 : requestAnimationFrame(tick)
      if (done) last = 0
    }
    const start = () => {
      if (frame || document.hidden) return
      frame = requestAnimationFrame(tick)
    }
    kick.current = start
    // A level while still: wake only when it would move the wave (a room's hum costs a comparison, no frame).
    const unsubscribe = source.subscribe(() => {
      if (!frame && input.current.state !== 'idle' && targetAmplitude(source.read(performance.now())) > 0) start()
    })
    const onVisibility = () => {
      if (document.hidden) {
        cancelAnimationFrame(frame)
        frame = 0
        last = 0
      } else start()
    }
    const onReduced = () => {
      input.current.still = !!reduced?.matches
      start()
    }
    document.addEventListener('visibilitychange', onVisibility)
    reduced?.addEventListener?.('change', onReduced)
    draw()
    start()
    return () => {
      cancelAnimationFrame(frame)
      frame = 0
      kick.current = () => {}
      unsubscribe()
      document.removeEventListener('visibilitychange', onVisibility)
      reduced?.removeEventListener?.('change', onReduced)
    }
  }, [source])

  return (
    <span
      ref={box}
      aria-hidden
      data-wave-state={state}
      className={cn('level-wave relative inline-grid h-4 w-6 shrink-0 place-items-center', className)}
    >
      <svg
        viewBox={`0 0 ${WAVE_BOX.width} ${WAVE_BOX.height}`}
        width={WAVE_BOX.width}
        height={WAVE_BOX.height}
        className="level-wave-lines"
      >
        <path ref={back} className="level-wave-back" d={wavePath(0, 0, BACK)} />
        <path ref={front} className="level-wave-front" d={wavePath(0, 0, FRONT)} />
      </svg>
      {cover !== null ? (
        <span className="level-wave-cover" inert={!covered}>
          {cover}
        </span>
      ) : null}
    </span>
  )
}
