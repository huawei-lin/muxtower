import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { Dialog, DialogContent } from './dialog'
import {
  clampPan,
  DOUBLE_TAP_ZOOM,
  guardStageGestures,
  IDENTITY_ZOOM,
  measureStage,
  MIN_ZOOM,
  ZOOM_RESET_EPSILON,
  zoomAtPoint,
  type ZoomTransform,
} from './image-zoom'
import { ink } from './intents'

const SWIPE_PX = 50 // a sideways move this far, let go: the next or the previous picture
const TAP_SLOP_PX = 10
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_DIST_PX = 48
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
 * go to the previous or next, "3 / 7" says where; a two-finger pinch, trackpad pinch, or double tap (or
 * double click) zooms a picture in, and the zoomed picture follows a drag; Esc or a tap outside closes. A
 * video is the browser's own player: a tap on it is the player's (never captured, never a zoom), a drag
 * along its controls scrubs rather than swipes, and it pauses when the viewer moves on or closes. Its pointer
 * events stay in it: a swipe here never turns the page's views or goes back.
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
  const [stageEl, setStageEl] = useState<HTMLDivElement | null>(null)
  const transformRef = useRef<ZoomTransform>(IDENTITY_ZOOM)
  const stage = useRef<HTMLDivElement | null>(null)
  const content = useRef<HTMLDivElement | null>(null)
  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map())
  const single = useRef<SingleGesture | null>(null)
  const pinch = useRef<PinchGesture | null>(null)
  const lastTap = useRef({ time: Number.NEGATIVE_INFINITY, x: 0, y: 0 })

  const setStageRef = useCallback((node: HTMLDivElement | null) => {
    stage.current = node
    setStageEl(node)
  }, [])

  const applyTransform = useCallback((next: ZoomTransform) => {
    transformRef.current = next
    setTransform(next)
  }, [])

  const resetPointers = useCallback(() => {
    pointers.current.clear()
    single.current = null
    pinch.current = null
    setInteracting(false)
  }, [])

  const resetZoom = useCallback(() => {
    resetPointers()
    applyTransform(IDENTITY_ZOOM)
  }, [applyTransform, resetPointers])

  useEffect(() => {
    resetZoom()
  }, [open, at, resetZoom])

  useEffect(() => {
    if (!stageEl) return
    return guardStageGestures(stageEl, {
      isZoomed: () => transformRef.current.scale > MIN_ZOOM,
      isVideoTarget: (target) => target instanceof HTMLVideoElement,
      onWheelZoom: (factor, clientX, clientY) => {
        if (stage.current?.querySelector('video')) return
        const cur = transformRef.current
        const nextScale = cur.scale * factor
        if (nextScale <= ZOOM_RESET_EPSILON) return void applyTransform(IDENTITY_ZOOM)
        const focal = { x: clientX, y: clientY }
        applyTransform(zoomAtPoint(cur, nextScale, focal, focal, measureStage(stage.current, content.current)))
      },
    })
  }, [stageEl, applyTransform])

  const pause = () => stage.current?.querySelectorAll('video').forEach((v) => v.pause())

  const go = (by: number) => {
    const next = at + by
    if (next < 0 || next >= count) return
    pause()
    resetZoom()
    onIndexChange(next)
  }

  const beginPinch = () => {
    const pts = Array.from(pointers.current.values())
    const p1 = pts[0]
    const p2 = pts[1]
    if (!p1 || !p2) return
    pinch.current = {
      startDist: Math.max(Math.hypot(p2.x - p1.x, p2.y - p1.y), 1),
      startMid: { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 },
      start: transformRef.current,
    }
    single.current = null
    lastTap.current.time = Number.NEGATIVE_INFINITY
    setInteracting(true)
  }

  const down = (e: PointerEvent<HTMLDivElement>) => {
    e.stopPropagation()
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const video = onVideo(e)
    if (video === 'controls') return void resetPointers()
    if (!video) e.currentTarget.setPointerCapture?.(e.pointerId)
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pointers.current.size >= 2) {
      if (!video && !stage.current?.querySelector('video')) beginPinch()
      return
    }
    const cur = transformRef.current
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
  }

  const moveTo = (e: PointerEvent<HTMLDivElement>) => {
    e.stopPropagation()
    if (!pointers.current.has(e.pointerId)) return
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const activePinch = pinch.current
    if (activePinch && pointers.current.size >= 2) {
      const pts = Array.from(pointers.current.values())
      const p1 = pts[0]!
      const p2 = pts[1]!
      const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y)
      const mid = { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 }
      const nextScale = activePinch.start.scale * (dist / activePinch.startDist)
      const metrics = measureStage(stage.current, content.current)
      applyTransform(zoomAtPoint(activePinch.start, nextScale, activePinch.startMid, mid, metrics))
      return
    }
    const g = single.current
    if (!g || g.pointerId !== e.pointerId) return
    g.dx = e.clientX - g.x
    g.dy = e.clientY - g.y
    const cur = transformRef.current
    if (cur.scale > MIN_ZOOM) {
      const clamped = clampPan(cur.scale, g.from.x + g.dx, g.from.y + g.dy, measureStage(stage.current, content.current))
      applyTransform({ scale: cur.scale, x: clamped.x, y: clamped.y })
    }
  }

  const finishPointer = (e: PointerEvent<HTMLDivElement>, cancelled: boolean) => {
    e.stopPropagation()
    if (!pointers.current.has(e.pointerId)) return
    pointers.current.delete(e.pointerId)

    if (pointers.current.size >= 2) {
      if (pinch.current) beginPinch()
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
        if (transformRef.current.scale > MIN_ZOOM) {
          applyTransform(IDENTITY_ZOOM)
        } else {
          const pt = { x: e.clientX, y: e.clientY }
          applyTransform(zoomAtPoint(IDENTITY_ZOOM, DOUBLE_TAP_ZOOM, pt, pt, measureStage(stage.current, content.current)))
        }
        lastTap.current.time = Number.NEGATIVE_INFINITY
      } else {
        lastTap.current = { time: now, x: e.clientX, y: e.clientY }
      }
      return
    }

    if (transformRef.current.scale <= MIN_ZOOM && Math.abs(g.dx) > SWIPE_PX && Math.abs(g.dx) > Math.abs(g.dy)) {
      go(g.dx < 0 ? 1 : -1)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => (o ? undefined : (pause(), resetZoom(), onClose()))}>
      {open ? (
        <DialogContent
          title={title(at)}
          description={description?.(at)}
          className="sm:max-w-5xl"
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
              onPointerDown={down}
              onPointerMove={moveTo}
              onPointerUp={(e) => finishPointer(e, false)}
              onPointerCancel={(e) => finishPointer(e, true)}
            >
              <div
                ref={content}
                className={cn(
                  'flex max-h-[70dvh] max-w-full items-center justify-center [&_img]:max-h-[70dvh] [&_img]:max-w-full [&_img]:object-contain',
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
