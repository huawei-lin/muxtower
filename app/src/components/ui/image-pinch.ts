import { PinchGesture } from '@use-gesture/vanilla'

export type Point = { x: number; y: number }

/** The recognizer tracks native touches (or desktop Safari GestureEvents). Only the image
 *  stage owns wheel zoom. Keep ordinary scrolling and all events over the player native. */
export function bindPinch(
  stage: HTMLElement,
  start: (mid: Point) => void,
  move: (ratio: number, mid: Point) => void,
  wheel: (factor: number, at: Point) => void,
) {
  const events = new AbortController()
  const { signal } = events
  let active = false
  const gesture = new PinchGesture(
    stage,
    ({ first, last, movement: [ratio], origin: [x, y] }) => {
      active = !last
      if (first) start({ x, y })
      else if (!last && Number.isFinite(ratio)) move(ratio, { x, y })
    },
    { pointer: { touch: true }, pinchOnWheel: false, from: () => [1, 0], eventOptions: { passive: false } },
  )
  // Safari on a touchscreen may also emit GestureEvents for the touches being handled.
  const prevent = (e: Event) => {
    if (active && e.cancelable) e.preventDefault()
  }
  stage.addEventListener('gesturestart', prevent, { passive: false, signal })
  stage.addEventListener('gesturechange', prevent, { passive: false, signal })
  stage.addEventListener('touchmove', prevent, { passive: false, signal })
  stage.addEventListener(
    'wheel',
    (e) => {
      if (!e.ctrlKey || !e.deltaY || e.defaultPrevented) return
      if (e.cancelable) e.preventDefault()
      if (!active) wheel(Math.exp(-e.deltaY * 0.01), { x: e.clientX, y: e.clientY })
    },
    { passive: false, signal },
  )
  return () => {
    events.abort()
    gesture.destroy()
  }
}
