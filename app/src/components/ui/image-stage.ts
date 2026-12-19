import { bindPinch, type Point } from './image-pinch'
import {
  clampPan,
  DOUBLE_TAP_ZOOM,
  IDENTITY_ZOOM,
  measureStage,
  ZOOM_RESET_EPSILON,
  zoomAtPoint,
  type StageMetrics,
  type ZoomTransform,
} from './image-zoom'

const SWIPE_PX = 50
const TAP_SLOP_PX = 10
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_DIST_PX = 48
const LONG_PRESS_MS = 450
const CONTROLS_PX = 72 // native play/pause row and timeline at the foot of a video

const point = (e: PointerEvent) => ({ x: e.clientX, y: e.clientY })

/** Lifetime of one gallery stage. Keep motion off React's render path and measure at the
 *  start of an interaction or on layout changes, never as the fingers move. */
export function bindStage(stage: HTMLElement, go: (by: number) => void, onLongPress?: () => void) {
  const content = stage.firstElementChild as HTMLElement
  const events = new AbortController()
  const { signal } = events
  const pointers = new Map<number, Point>()
  let image: HTMLImageElement | null = null
  let pinch: ReturnType<typeof bindPinch> | undefined
  let metrics: StageMetrics | undefined
  let current = IDENTITY_ZOOM
  let base = current
  let origin: Point = current
  let multi = false
  let blocked = false
  let moved = false
  let tap: (Point & { time: number }) | null = null
  let holdTimer: number | undefined
  let held = false

  const clearHold = () => {
    if (holdTimer === undefined) return
    window.clearTimeout(holdTimer)
    holdTimer = undefined
  }

  function paint(next: ZoomTransform) {
    current = next
    content.style.transform = next.scale === 1 ? '' : `translate3d(${next.x}px, ${next.y}px, 0) scale(${next.scale})`
  }

  function bounds() {
    return (metrics ??= measureStage(stage, image!, current.scale))
  }

  function resize() {
    metrics = undefined
    if (!image || current.scale === 1) return
    paint({ scale: current.scale, ...clampPan(current.scale, current.x, current.y, bounds()) })
  }

  function reset() {
    clearHold()
    held = false
    tap = null
    metrics = undefined
    pinch?.()
    pinch = undefined
    for (const id of pointers.keys()) if (stage.hasPointerCapture?.(id)) stage.releasePointerCapture(id)
    pointers.clear()
    multi = false
    paint(IDENTITY_ZOOM)
  }

  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
  observer?.observe(stage)
  function sync() {
    const next = content.querySelector('img')
    if (image) observer?.unobserve(image)
    reset()
    image = next
    if (!image) return
    observer?.observe(image)
    listen()
  }
  function listen() {
    if (blocked || !image || pinch) return
    pinch = bindPinch(
      stage,
      (mid) => {
        clearHold()
        tap = null
        base = current
        origin = mid
        metrics = undefined
      },
      (ratio, mid) => {
        paint(zoomAtPoint(base, base.scale * ratio, origin, mid, bounds()))
      },
      (factor, at) => {
        if (pointers.size) return
        tap = null
        const scale = current.scale * factor
        paint(scale <= ZOOM_RESET_EPSILON ? IDENTITY_ZOOM : zoomAtPoint(current, scale, at, at, bounds()))
      },
    )
  }
  // A slide can resolve from a loading indicator to a picture or a player without changing index.
  const changes = new MutationObserver(sync)
  changes.observe(content, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'] })
  sync()
  stage.addEventListener('load', resize, { capture: true, signal })
  // Once a gesture breaks, wait for the entire group to lift. A new recognizer cannot
  // inherit any contacts or a scale from the abandoned gesture.
  function block() {
    blocked = true
    reset()
  }
  function resume() {
    blocked = false
    listen()
  }
  const dialog = stage.closest<HTMLElement>('[role="dialog"]')
  const passive = { passive: true, signal }
  dialog?.addEventListener(
    'touchstart',
    (e) => {
      if (pointers.size && e.touches.length > 1 && Array.from(e.touches).some((t) => t.target instanceof Node && !stage.contains(t.target)))
        block()
    },
    passive,
  )
  function end(e: TouchEvent) {
    if (e.type === 'touchcancel' && pointers.size && e.target instanceof Node && stage.contains(e.target)) block()
    if (blocked && !e.touches.length) resume()
  }
  dialog?.addEventListener('touchend', end, passive)
  dialog?.addEventListener('touchcancel', end, passive)

  stage.addEventListener(
    'pointerdown',
    (e) => {
      e.stopPropagation()
      if (e.button !== 0 || (e.target instanceof Element && e.target.closest('button, a, input'))) return
      if (blocked && e.pointerType === 'touch' && e.isPrimary) resume()
      if (blocked) return
      if (pointers.size >= 2) return block()
      const control = e.target instanceof HTMLVideoElement && e.clientY > e.target.getBoundingClientRect().bottom - CONTROLS_PX
      if (image) stage.setPointerCapture?.(e.pointerId)
      origin = point(e)
      base = current
      pointers.set(e.pointerId, origin)
      if (control || pointers.size > 1) {
        clearHold()
        multi = true
        tap = null
      } else {
        moved = false
        held = false
        if (current.scale > 1) metrics = undefined
        if (onLongPress && e.pointerType === 'touch' && !content.querySelector('video') && (image || content.querySelector('svg'))) {
          holdTimer = window.setTimeout(() => {
            holdTimer = undefined
            held = true
            tap = null
            for (const id of pointers.keys()) if (stage.hasPointerCapture?.(id)) stage.releasePointerCapture(id)
            pointers.clear()
            onLongPress()
          }, LONG_PRESS_MS)
        }
      }
    },
    { signal },
  )

  stage.addEventListener(
    'pointermove',
    (e) => {
      e.stopPropagation()
      if (!pointers.has(e.pointerId)) return
      pointers.set(e.pointerId, point(e))
      if (pointers.size !== 1) return
      const dx = e.clientX - origin.x
      const dy = e.clientY - origin.y
      if (Math.hypot(dx, dy) >= TAP_SLOP_PX) {
        moved = true
        clearHold()
      }
      if (base.scale > 1) paint({ scale: base.scale, ...clampPan(base.scale, base.x + dx, base.y + dy, bounds()) })
    },
    { signal },
  )

  stage.addEventListener(
    'pointerup',
    (e) => {
      e.stopPropagation()
      clearHold()
      if (held) {
        held = false
        return
      }
      if (!pointers.delete(e.pointerId)) return
      if (multi) {
        if (current.scale <= ZOOM_RESET_EPSILON) paint(IDENTITY_ZOOM)
        base = current
        if (pointers.size === 1) origin = pointers.values().next().value!
        multi = pointers.size > 0
        return
      }
      const dx = e.clientX - origin.x
      const dy = e.clientY - origin.y
      if (moved || Math.hypot(dx, dy) >= TAP_SLOP_PX) {
        tap = null
        if (current.scale === 1 && Math.abs(dx) > SWIPE_PX && Math.abs(dx) > Math.abs(dy)) go(dx < 0 ? 1 : -1)
        return
      }
      if (!image) return
      const at = point(e)
      if (tap && e.timeStamp - tap.time < DOUBLE_TAP_MS && Math.hypot(at.x - tap.x, at.y - tap.y) < DOUBLE_TAP_DIST_PX) {
        tap = null
        metrics = undefined
        paint(current.scale > 1 ? IDENTITY_ZOOM : zoomAtPoint(current, DOUBLE_TAP_ZOOM, at, at, bounds()))
      } else tap = { ...at, time: e.timeStamp }
    },
    { signal },
  )

  const cancel = (e: PointerEvent) => {
    e.stopPropagation()
    if (!pointers.has(e.pointerId)) return
    block()
    if (e.pointerType !== 'touch') resume()
  }
  stage.addEventListener('pointercancel', cancel, { signal })
  stage.addEventListener('lostpointercapture', cancel, { signal })
  stage.addEventListener(
    'pointerleave',
    (e) => {
      if (!image && e.pointerType === 'mouse') cancel(e)
    },
    { signal },
  )
  stage.addEventListener(
    'contextmenu',
    (e) => {
      if (holdTimer !== undefined || held) e.preventDefault()
    },
    { signal },
  )
  return () => {
    events.abort()
    changes.disconnect()
    observer?.disconnect()
    reset()
  }
}
