import { ChevronLeft, ChevronRight, Download } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { Dialog, DialogContent } from './dialog'
import { prepareStageImage, savePreparedImage, type PreparedImage } from './image-save'
import {
  clampPan,
  DOUBLE_TAP_ZOOM,
  IDENTITY_ZOOM,
  measureStage,
  MIN_ZOOM,
  wheelZoomFactor,
  ZOOM_RESET_EPSILON,
  zoomAtPoint,
  type ZoomTransform,
} from './image-zoom'
import { ink } from './intents'

const SWIPE_PX = 50 // a sideways move this far, let go: the next or the previous picture
const TAP_SLOP_PX = 10
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_DIST_PX = 48
const LONG_PRESS_MS = 450
const CONTROLS_PX = 56 // the foot of a video, where the browser draws its controls: a drag there scrubs

/** Where a pointer went down on a video (`VideoPlayer`): on its controls, or on its picture. */
function onVideo(e: PointerEvent<HTMLDivElement>): 'controls' | 'picture' | null {
  const target = e.target
  if (!(target instanceof HTMLVideoElement)) return null
  return e.clientY > target.getBoundingClientRect().bottom - CONTROLS_PX ? 'controls' : 'picture'
}

interface SingleGesture {
  pointerId: number
  x: number
  y: number
  dx: number
  dy: number
  from: { x: number; y: number }
  wasPinch: boolean
  onVideo: boolean
}

interface PinchGesture {
  startDist: number
  startMid: { x: number; y: number }
  start: ZoomTransform
}

/**
 * Pictures and videos shown large, one at a time, in a dialog: `count` of them, `index` the one shown, each
 * drawn by `slide(i)` (an <img>, or a `VideoPlayer`). ←/→ (and the arrows on screen with a mouse) or a swipe
 * go to the previous or next, "3 / 7" says where; a mouse wheel, two-finger pinch, trackpad pinch, or double tap (or
 * double click) zooms a picture in, and the zoomed picture follows a drag; a touch long-press offers to save
 * the picture; Esc or a tap outside closes. A video is the browser's own player: a tap on it is the player's
 * (never captured, never a zoom), a drag along its controls scrubs rather than swipes, and it pauses when the
 * viewer moves on or closes. Its pointer events stay in it: a swipe here never turns the page's views or goes
 * back.
 */
export function ImageViewer({
  count,
  index,
  onIndexChange,
  onClose,
  title,
  description,
  slide,
}: {
  count: number
  index: number | null // null: closed
  onIndexChange: (index: number) => void
  onClose: () => void
  title: (index: number) => string
  description?: (index: number) => ReactNode
  slide: (index: number) => ReactNode
}) {
  const open = index !== null && count > 0
  const at = Math.min(Math.max(index ?? 0, 0), Math.max(count - 1, 0))
  const [transform, setTransform] = useState<ZoomTransform>(IDENTITY_ZOOM)
  const [interacting, setInteracting] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  const [stageEl, setStageEl] = useState<HTMLDivElement | null>(null)
  const transformRef = useRef<ZoomTransform>(IDENTITY_ZOOM)
  const stage = useRef<HTMLDivElement | null>(null)
  const content = useRef<HTMLDivElement | null>(null)
  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map())
  const single = useRef<SingleGesture | null>(null)
  const pinch = useRef<PinchGesture | null>(null)
  const touchPinch = useRef<PinchGesture | null>(null)
  const lastTap = useRef({ time: Number.NEGATIVE_INFINITY, x: 0, y: 0 })
  const holdTimer = useRef<number | undefined>(undefined)
  const held = useRef(false)
  const prepared = useRef<PreparedImage | null>(null)

  const setStageRef = useCallback((node: HTMLDivElement | null) => {
    stage.current = node
    setStageEl(node)
  }, [])

  const applyTransform = useCallback((next: ZoomTransform) => {
    transformRef.current = next
    setTransform(next)
  }, [])

  const clearHold = useCallback(() => {
    if (holdTimer.current === undefined) return
    window.clearTimeout(holdTimer.current)
    holdTimer.current = undefined
  }, [])

  const resetPointers = useCallback(() => {
    clearHold()
    held.current = false
    pointers.current.clear()
    single.current = null
    pinch.current = null
    touchPinch.current = null
    setInteracting(false)
  }, [clearHold])

  const resetZoom = useCallback(() => {
    resetPointers()
    setSaveOpen(false)
    prepared.current = null
    applyTransform(IDENTITY_ZOOM)
  }, [applyTransform, resetPointers])

  useEffect(() => {
    resetZoom()
  }, [open, at, resetZoom])

  useEffect(() => clearHold, [clearHold])

  useEffect(() => {
    if (!stageEl) return
    const isVideoSlide = (target: EventTarget | null) =>
      target instanceof HTMLVideoElement || Boolean(stage.current?.querySelector('video'))
    const snapshotTouches = (e: TouchEvent) => {
      const t0 = e.touches[0]
      const t1 = e.touches[1]
      if (!t0 || !t1) return
      touchPinch.current = {
        startDist: Math.max(Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY), 1),
        startMid: { x: (t0.clientX + t1.clientX) / 2, y: (t0.clientY + t1.clientY) / 2 },
        start: transformRef.current,
      }
      pinch.current = null
      single.current = null
      pointers.current.clear()
      lastTap.current.time = Number.NEGATIVE_INFINITY
      clearHold()
      setInteracting(true)
    }
    const onTouchStart = (e: TouchEvent) => {
      if (isVideoSlide(e.target)) return
      if (e.touches.length === 1) {
        pointers.current.clear()
        touchPinch.current = null
      } else if (e.touches.length >= 2) {
        snapshotTouches(e)
      }
    }
    const onTouchMove = (e: TouchEvent) => {
      if (isVideoSlide(e.target)) return
      if (e.touches.length >= 2) {
        if (e.cancelable) e.preventDefault()
        clearHold()
        if (!touchPinch.current) return void snapshotTouches(e)
        const t0 = e.touches[0]!
        const t1 = e.touches[1]!
        const dist = Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY)
        const mid = { x: (t0.clientX + t1.clientX) / 2, y: (t0.clientY + t1.clientY) / 2 }
        const nextScale = touchPinch.current.start.scale * (dist / touchPinch.current.startDist)
        applyTransform(
          zoomAtPoint(touchPinch.current.start, nextScale, touchPinch.current.startMid, mid, measureStage(stage.current, content.current)),
        )
        return
      }
      if (transformRef.current.scale > MIN_ZOOM && e.cancelable) e.preventDefault()
    }
    const onTouchEnd = (e: TouchEvent) => {
      if (e.touches.length !== 1) clearHold()
      if (e.touches.length >= 2) {
        if (touchPinch.current) snapshotTouches(e)
        return
      }
      if (e.touches.length === 1 && touchPinch.current) {
        touchPinch.current = null
        if (transformRef.current.scale <= ZOOM_RESET_EPSILON) applyTransform(IDENTITY_ZOOM)
        const t = e.touches[0]!
        const cur = transformRef.current
        single.current = {
          pointerId: -1,
          x: t.clientX,
          y: t.clientY,
          dx: 0,
          dy: 0,
          from: { x: cur.x, y: cur.y },
          wasPinch: true,
          onVideo: false,
        }
        setInteracting(cur.scale > MIN_ZOOM)
        return
      }
      if (e.touches.length === 0) {
        const hadPinch = touchPinch.current !== null
        touchPinch.current = null
        pinch.current = null
        if (hadPinch || e.type === 'touchcancel') {
          single.current = null
          pointers.current.clear()
          setInteracting(false)
          if (transformRef.current.scale <= ZOOM_RESET_EPSILON) applyTransform(IDENTITY_ZOOM)
        }
      }
    }
    const onGesture = (e: Event) => {
      if (isVideoSlide(e.target)) return
      if (e.cancelable) e.preventDefault()
    }
    const onWheel = (e: WheelEvent) => {
      if (isVideoSlide(e.target)) return
      if (!e.deltaY || !Number.isFinite(e.deltaY) || e.defaultPrevented || e.altKey || e.metaKey) return
      if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) return
      if (e.cancelable) e.preventDefault()
      if (pointers.current.size > 0 || touchPinch.current) return
      lastTap.current.time = Number.NEGATIVE_INFINITY
      const cur = transformRef.current
      const nextScale = cur.scale * wheelZoomFactor(e)
      if (nextScale <= ZOOM_RESET_EPSILON) return void applyTransform(IDENTITY_ZOOM)
      const focal = { x: e.clientX, y: e.clientY }
      applyTransform(zoomAtPoint(cur, nextScale, focal, focal, measureStage(stage.current, content.current)))
    }
    stageEl.addEventListener('touchstart', onTouchStart, { passive: true })
    stageEl.addEventListener('touchmove', onTouchMove, { passive: false })
    stageEl.addEventListener('touchend', onTouchEnd, { passive: true })
    stageEl.addEventListener('touchcancel', onTouchEnd, { passive: true })
    stageEl.addEventListener('gesturestart', onGesture, { passive: false })
    stageEl.addEventListener('gesturechange', onGesture, { passive: false })
    stageEl.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      stageEl.removeEventListener('touchstart', onTouchStart)
      stageEl.removeEventListener('touchmove', onTouchMove)
      stageEl.removeEventListener('touchend', onTouchEnd)
      stageEl.removeEventListener('touchcancel', onTouchEnd)
      stageEl.removeEventListener('gesturestart', onGesture)
      stageEl.removeEventListener('gesturechange', onGesture)
      stageEl.removeEventListener('wheel', onWheel)
    }
  }, [stageEl, applyTransform, clearHold])

  const pause = () => stage.current?.querySelectorAll('video').forEach((v) => v.pause())

  const go = (by: number) => {
    const next = at + by
    if (next < 0 || next >= count) return
    pause()
    resetZoom()
    onIndexChange(next)
  }

  const beginPointerPinch = () => {
    const pts = Array.from(pointers.current.values())
    if (!pts[0] || !pts[1]) return
    pinch.current = {
      startDist: Math.max(Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y), 1),
      startMid: { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 },
      start: transformRef.current,
    }
    single.current = null
    clearHold()
    lastTap.current.time = Number.NEGATIVE_INFINITY
    setInteracting(true)
  }

  const down = (e: PointerEvent<HTMLDivElement>) => {
    e.stopPropagation()
    if (touchPinch.current) return
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const video = onVideo(e)
    if (video === 'controls') return void resetPointers()
    if (!video && e.pointerType !== 'touch') e.currentTarget.setPointerCapture?.(e.pointerId)
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pointers.current.size >= 2) {
      if (!video && !stage.current?.querySelector('video')) beginPointerPinch()
      return
    }
    const cur = transformRef.current
    held.current = false
    single.current = {
      pointerId: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      dx: 0,
      dy: 0,
      from: { x: cur.x, y: cur.y },
      wasPinch: false,
      onVideo: video !== null,
    }
    if (cur.scale > MIN_ZOOM) setInteracting(true)
    if (e.pointerType === 'touch' && !video && !stage.current?.querySelector('video') && stage.current?.querySelector('img, svg')) {
      clearHold()
      holdTimer.current = window.setTimeout(() => {
        holdTimer.current = undefined
        held.current = true
        single.current = null
        pointers.current.clear()
        setInteracting(false)
        navigator.vibrate?.(10)
        prepared.current = null
        void prepareStageImage(stage.current, title(at)).then((item) => (prepared.current = item))
        setSaveOpen(true)
      }, LONG_PRESS_MS)
    }
  }

  const moveTo = (e: PointerEvent<HTMLDivElement>) => {
    e.stopPropagation()
    if (touchPinch.current) return
    if (!pointers.current.has(e.pointerId)) {
      const g = single.current
      if (g && g.pointerId === -1 && transformRef.current.scale > MIN_ZOOM) {
        g.dx = e.clientX - g.x
        g.dy = e.clientY - g.y
        const clamped = clampPan(transformRef.current.scale, g.from.x + g.dx, g.from.y + g.dy, measureStage(stage.current, content.current))
        applyTransform({ scale: transformRef.current.scale, x: clamped.x, y: clamped.y })
      }
      return
    }
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const activePinch = pinch.current
    if (activePinch && pointers.current.size >= 2) {
      const pts = Array.from(pointers.current.values())
      const dist = Math.hypot(pts[1]!.x - pts[0]!.x, pts[1]!.y - pts[0]!.y)
      const mid = { x: (pts[0]!.x + pts[1]!.x) / 2, y: (pts[0]!.y + pts[1]!.y) / 2 }
      const nextScale = activePinch.start.scale * (dist / activePinch.startDist)
      applyTransform(zoomAtPoint(activePinch.start, nextScale, activePinch.startMid, mid, measureStage(stage.current, content.current)))
      return
    }
    const g = single.current
    if (!g || g.pointerId !== e.pointerId) return
    g.dx = e.clientX - g.x
    g.dy = e.clientY - g.y
    if (Math.hypot(g.dx, g.dy) >= TAP_SLOP_PX) clearHold()
    const cur = transformRef.current
    if (cur.scale > MIN_ZOOM) {
      const clamped = clampPan(cur.scale, g.from.x + g.dx, g.from.y + g.dy, measureStage(stage.current, content.current))
      applyTransform({ scale: cur.scale, x: clamped.x, y: clamped.y })
    }
  }

  const finishPointer = (e: PointerEvent<HTMLDivElement>, cancelled: boolean) => {
    e.stopPropagation()
    clearHold()
    if (held.current) {
      held.current = false
      pointers.current.delete(e.pointerId)
      return
    }
    if (touchPinch.current) return
    if (!pointers.current.delete(e.pointerId)) {
      if (single.current?.pointerId === -1) {
        single.current = null
        setInteracting(false)
      }
      return
    }

    if (pointers.current.size >= 2) {
      if (pinch.current) beginPointerPinch()
      return
    }

    if (pointers.current.size === 1) {
      if (pinch.current) {
        if (transformRef.current.scale <= ZOOM_RESET_EPSILON) applyTransform(IDENTITY_ZOOM)
        pinch.current = null
        const [remId, remPos] = Array.from(pointers.current.entries())[0]!
        const cur = transformRef.current
        single.current = {
          pointerId: remId,
          x: remPos.x,
          y: remPos.y,
          dx: 0,
          dy: 0,
          from: { x: cur.x, y: cur.y },
          wasPinch: true,
          onVideo: false,
        }
        setInteracting(cur.scale > MIN_ZOOM)
      }
      return
    }

    const g = single.current
    single.current = null
    pinch.current = null
    setInteracting(false)
    if (transformRef.current.scale <= ZOOM_RESET_EPSILON) applyTransform(IDENTITY_ZOOM)
    if (cancelled || !g || g.wasPinch) return

    const tapped = Math.abs(g.dx) < TAP_SLOP_PX && Math.abs(g.dy) < TAP_SLOP_PX
    if (tapped) {
      if (g.onVideo || e.target instanceof HTMLVideoElement) return // the player's: play, pause, show its controls
      const now = Date.now()
      const dist = Math.hypot(e.clientX - lastTap.current.x, e.clientY - lastTap.current.y)
      if (now - lastTap.current.time < DOUBLE_TAP_MS && dist < DOUBLE_TAP_DIST_PX) {
        if (transformRef.current.scale > MIN_ZOOM) applyTransform(IDENTITY_ZOOM)
        else {
          const pt = { x: e.clientX, y: e.clientY }
          applyTransform(zoomAtPoint(IDENTITY_ZOOM, DOUBLE_TAP_ZOOM, pt, pt, measureStage(stage.current, content.current)))
        }
        lastTap.current.time = Number.NEGATIVE_INFINITY
      } else lastTap.current = { time: now, x: e.clientX, y: e.clientY }
      return
    }

    if (transformRef.current.scale <= MIN_ZOOM && Math.abs(g.dx) > SWIPE_PX && Math.abs(g.dx) > Math.abs(g.dy)) go(g.dx < 0 ? 1 : -1)
  }

  const saveCurrent = () => {
    setSaveOpen(false)
    const ready = prepared.current
    if (ready) return void savePreparedImage(ready)
    void prepareStageImage(stage.current, title(at)).then((item) => (item ? savePreparedImage(item) : undefined))
  }

  return (
    <Dialog open={open} onOpenChange={(o) => (o ? undefined : (pause(), resetZoom(), onClose()))}>
      {open ? (
        <DialogContent
          title={title(at)}
          description={description?.(at)}
          className="sm:max-w-5xl"
          onEscapeKeyDown={(e) => {
            if (!saveOpen) return
            e.preventDefault()
            setSaveOpen(false)
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight') (e.preventDefault(), go(1))
            else if (e.key === 'ArrowLeft') (e.preventDefault(), go(-1))
          }}
        >
          <div className="relative flex min-h-0 items-center justify-center">
            <div
              ref={setStageRef}
              data-testid="image-stage"
              className="flex max-h-[70dvh] min-h-[55dvh] w-full touch-none items-center justify-center overflow-hidden select-none sm:min-h-[40dvh]"
              onContextMenu={(e) => {
                if (holdTimer.current !== undefined || held.current) e.preventDefault()
              }}
              onPointerDown={down}
              onPointerMove={moveTo}
              onPointerUp={(e) => finishPointer(e, false)}
              onPointerCancel={(e) => finishPointer(e, true)}
              onLostPointerCapture={(e) => finishPointer(e, true)}
            >
              <div
                ref={content}
                className={cn(
                  'flex max-h-[70dvh] max-w-full items-center justify-center [&_img]:max-h-[70dvh] [&_img]:max-w-full [&_img]:object-contain [&_img]:[-webkit-touch-callout:none]',
                  !interacting && 'transition-transform duration-150 motion-reduce:transition-none',
                )}
                style={
                  transform.scale > MIN_ZOOM
                    ? { transform: `translate3d(${transform.x}px, ${transform.y}px, 0) scale(${transform.scale})` }
                    : undefined
                }
              >
                {slide(at)}
              </div>
            </div>
            {saveOpen ? (
              <div
                role="menu"
                aria-label="Image actions"
                className="absolute inset-0 z-20 flex items-end justify-center rounded-md bg-overlay p-4"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation()
                  if (e.target === e.currentTarget) setSaveOpen(false)
                }}
              >
                <div className="flex w-full max-w-xs flex-col gap-2 rounded-lg border border-border bg-surface p-2 shadow-card">
                  <Button variant="primary" className="w-full" onClick={saveCurrent}>
                    <Download aria-hidden /> Save image
                  </Button>
                  <Button variant="secondary" className="w-full" onClick={() => setSaveOpen(false)}>
                    Cancel
                  </Button>
                </div>
              </div>
            ) : null}
            {count > 1 ? (
              <>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Previous"
                  disabled={at === 0}
                  onClick={() => go(-1)}
                  className="absolute left-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronLeft />
                </Button>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Next"
                  disabled={at === count - 1}
                  onClick={() => go(1)}
                  className="absolute right-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronRight />
                </Button>
              </>
            ) : null}
          </div>
          {count > 1 ? (
            <p className={`${ink.meta} ${ink.count} text-center`} aria-live="polite">
              {at + 1} / {count}
            </p>
          ) : null}
        </DialogContent>
      ) : null}
    </Dialog>
  )
}
