import { Download, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type MouseEvent, type PointerEvent } from 'react'
import { cn } from '@/lib/cn'
import { saveBlob } from '@/lib/save-blob'
import { Button } from './button'
import { ink, look } from './intents'

const MIN_SCALE = 1
const MAX_SCALE = 5
const STEP = 0.5
const DOUBLE_TAP_SCALE = 2
const RESET_EPSILON = 1.01
const TAP_SLOP_PX = 10
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_DIST_PX = 48
const LONG_PRESS_MS = 450
const TOUCH_DBLCLICK_SUPPRESS_MS = 500
const WHEEL_LINE_PX = 32
const WHEEL_PAGE_PX = 400
const PINCH_WHEEL_SENSITIVITY = 0.01
const MOUSE_WHEEL_SENSITIVITY = 0.0025
const MIME_EXT: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/avif': 'avif',
  'image/svg+xml': 'svg',
}
const KNOWN_EXT = /\.(?:png|jpe?g|webp|gif|avif|svg|bmp|ico)$/i

interface Transform {
  scale: number
  x: number
  y: number
}
interface SingleGesture {
  pointerId: number
  x: number
  y: number
  dx: number
  dy: number
  from: { x: number; y: number }
  wasPinch: boolean
}
interface PinchGesture {
  startDist: number
  startMid: { x: number; y: number }
  start: Transform
}

const IDENTITY: Transform = { scale: MIN_SCALE, x: 0, y: 0 }

function imageName(alt: string, mime?: string): string {
  const base =
    alt
      .trim()
      .replace(/[/\\:*?"<>|]+/g, '-')
      .replace(/^\.+/, '') || 'image'
  if (KNOWN_EXT.test(base)) return base
  const ext = MIME_EXT[mime?.split(';')[0]?.trim().toLowerCase() ?? '']
  return ext ? `${base}.${ext}` : base
}

async function prepareImageFile(src: string, alt: string): Promise<File | null> {
  try {
    const blob = await (await fetch(src)).blob()
    const type = blob.type || 'image/png'
    return new File([blob], imageName(alt, type), { type })
  } catch {
    return null
  }
}

async function saveImageFile(file: File | null, src: string, alt: string): Promise<void> {
  if (file) {
    const appleTouch =
      typeof navigator !== 'undefined' && navigator.maxTouchPoints > 0 && /iPhone|iPad|iPod|Macintosh/i.test(navigator.userAgent)
    if (appleTouch && typeof navigator.share === 'function' && (!navigator.canShare || navigator.canShare({ files: [file] }))) {
      try {
        await navigator.share({ files: [file] })
        return
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return
      }
    }
    saveBlob(file, file.name)
    return
  }
  const link = document.createElement('a')
  link.href = src
  link.download = imageName(alt)
  link.target = '_blank'
  link.rel = 'noopener noreferrer'
  document.body.append(link)
  link.click()
  link.remove()
}

/** Zoomable and pannable image stage for in-app file previews: buttons to zoom in/out/reset (100%–500%),
 *  mouse wheel zoom, two-finger pinch-to-zoom, trackpad pinch, double-tap/double-click to toggle 200% zoom,
 *  drag to pan, and touch long-press to save. */
export function ZoomableImage({
  src,
  alt,
  fullscreen = false,
  hidden = false,
}: {
  src: string
  alt: string
  fullscreen?: boolean
  hidden?: boolean
}) {
  const [transform, setTransform] = useState<Transform>(IDENTITY)
  const [interacting, setInteracting] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  const [stageEl, setStageEl] = useState<HTMLDivElement | null>(null)
  const transformRef = useRef<Transform>(IDENTITY)
  const stage = useRef<HTMLDivElement | null>(null)
  const img = useRef<HTMLImageElement | null>(null)
  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map())
  const single = useRef<SingleGesture | null>(null)
  const pinch = useRef<PinchGesture | null>(null)
  const touchPinch = useRef<PinchGesture | null>(null)
  const lastTap = useRef({ time: Number.NEGATIVE_INFINITY, x: 0, y: 0 })
  const lastTouchToggle = useRef(Number.NEGATIVE_INFINITY)
  const holdTimer = useRef<number | undefined>(undefined)
  const held = useRef(false)
  const preparedFile = useRef<File | null>(null)

  const setStageRef = useCallback((node: HTMLDivElement | null) => {
    stage.current = node
    setStageEl(node)
  }, [])

  const applyTransform = useCallback((next: Transform) => {
    transformRef.current = next
    setTransform(next)
  }, [])

  const clearHold = useCallback(() => {
    if (holdTimer.current === undefined) return
    window.clearTimeout(holdTimer.current)
    holdTimer.current = undefined
  }, [])

  const clampPan = useCallback((scale: number, x: number, y: number): { x: number; y: number } => {
    if (scale <= MIN_SCALE) return { x: 0, y: 0 }
    const stageNode = stage.current
    const imgNode = img.current
    if (!stageNode || !imgNode) return { x, y }
    const sw = stageNode.clientWidth || stageNode.getBoundingClientRect().width
    const sh = stageNode.clientHeight || stageNode.getBoundingClientRect().height
    const cw = imgNode.offsetWidth
    const ch = imgNode.offsetHeight
    if (sw <= 0 || sh <= 0 || cw <= 0 || ch <= 0) return { x, y }
    const maxX = Math.max(0, (cw * scale - sw) / 2)
    const maxY = Math.max(0, (ch * scale - sh) / 2)
    return { x: Math.min(maxX, Math.max(-maxX, x)), y: Math.min(maxY, Math.max(-maxY, y)) }
  }, [])

  const zoomAt = useCallback(
    (base: Transform, nextScale: number, startFocal: { x: number; y: number }, currFocal: { x: number; y: number }): Transform => {
      const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, nextScale))
      if (scale <= MIN_SCALE) return IDENTITY
      const rect = stage.current?.getBoundingClientRect()
      if (!rect || (rect.width === 0 && rect.height === 0)) return { scale, x: base.x, y: base.y }
      const cx = rect.left + rect.width / 2
      const cy = rect.top + rect.height / 2
      const u = (startFocal.x - cx - base.x) / base.scale
      const v = (startFocal.y - cy - base.y) / base.scale
      const clamped = clampPan(scale, currFocal.x - cx - scale * u, currFocal.y - cy - scale * v)
      return { scale, x: clamped.x, y: clamped.y }
    },
    [clampPan],
  )

  const setZoom = (next: number) => {
    const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round(next * 100) / 100))
    if (scale <= MIN_SCALE) return void applyTransform(IDENTITY)
    const cur = transformRef.current
    const clamped = clampPan(scale, cur.x, cur.y)
    applyTransform({ scale, x: clamped.x, y: clamped.y })
  }

  useEffect(() => clearHold, [clearHold])

  useEffect(() => {
    if (!stageEl) return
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
      if (e.touches.length === 1) {
        pointers.current.clear()
        touchPinch.current = null
      } else if (e.touches.length >= 2) {
        snapshotTouches(e)
      }
    }
    const onTouchMove = (e: TouchEvent) => {
      if (e.touches.length >= 2) {
        if (e.cancelable) e.preventDefault()
        clearHold()
        if (!touchPinch.current) return void snapshotTouches(e)
        const t0 = e.touches[0]!
        const t1 = e.touches[1]!
        const dist = Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY)
        const mid = { x: (t0.clientX + t1.clientX) / 2, y: (t0.clientY + t1.clientY) / 2 }
        applyTransform(
          zoomAt(
            touchPinch.current.start,
            touchPinch.current.start.scale * (dist / touchPinch.current.startDist),
            touchPinch.current.startMid,
            mid,
          ),
        )
        return
      }
      if (transformRef.current.scale > MIN_SCALE && e.cancelable) e.preventDefault()
    }
    const onTouchEnd = (e: TouchEvent) => {
      if (e.touches.length !== 1) clearHold()
      if (e.touches.length >= 2) {
        if (touchPinch.current) snapshotTouches(e)
        return
      }
      if (e.touches.length === 1 && touchPinch.current) {
        touchPinch.current = null
        if (transformRef.current.scale <= RESET_EPSILON) applyTransform(IDENTITY)
        const t = e.touches[0]!
        const cur = transformRef.current
        single.current = { pointerId: -1, x: t.clientX, y: t.clientY, dx: 0, dy: 0, from: { x: cur.x, y: cur.y }, wasPinch: true }
        setInteracting(cur.scale > MIN_SCALE)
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
          if (transformRef.current.scale <= RESET_EPSILON) applyTransform(IDENTITY)
        }
      }
    }
    const onGesture = (e: Event) => {
      if (e.cancelable) e.preventDefault()
    }
    const onWheel = (e: WheelEvent) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY) || e.defaultPrevented || e.altKey || e.metaKey) return
      if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) return
      if (e.cancelable) e.preventDefault()
      if (pointers.current.size > 0 || touchPinch.current) return
      lastTap.current.time = Number.NEGATIVE_INFINITY
      const cur = transformRef.current
      const px = e.deltaMode === 1 ? e.deltaY * WHEEL_LINE_PX : e.deltaMode === 2 ? e.deltaY * WHEEL_PAGE_PX : e.deltaY
      const nextScale = cur.scale * Math.exp(-px * (e.ctrlKey ? PINCH_WHEEL_SENSITIVITY : MOUSE_WHEEL_SENSITIVITY))
      if (nextScale <= RESET_EPSILON) return void applyTransform(IDENTITY)
      const pt = { x: e.clientX, y: e.clientY }
      applyTransform(zoomAt(cur, nextScale, pt, pt))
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
  }, [stageEl, applyTransform, clearHold, zoomAt])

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
    if (touchPinch.current) return
    if (e.pointerType === 'mouse' && e.button !== 0) return
    if (e.pointerType !== 'touch') {
      if (transformRef.current.scale > MIN_SCALE) e.preventDefault()
      e.currentTarget.setPointerCapture?.(e.pointerId)
    }
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pointers.current.size >= 2) return void beginPointerPinch()
    const cur = transformRef.current
    held.current = false
    single.current = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, dx: 0, dy: 0, from: { x: cur.x, y: cur.y }, wasPinch: false }
    if (cur.scale > MIN_SCALE) setInteracting(true)
    if (e.pointerType === 'touch') {
      clearHold()
      holdTimer.current = window.setTimeout(() => {
        holdTimer.current = undefined
        held.current = true
        single.current = null
        pointers.current.clear()
        setInteracting(false)
        navigator.vibrate?.(10)
        preparedFile.current = null
        void prepareImageFile(src, alt).then((f) => (preparedFile.current = f))
        setSaveOpen(true)
      }, LONG_PRESS_MS)
    }
  }

  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (touchPinch.current) return
    if (!pointers.current.has(e.pointerId)) {
      const g = single.current
      if (g && g.pointerId === -1 && transformRef.current.scale > MIN_SCALE) {
        g.dx = e.clientX - g.x
        g.dy = e.clientY - g.y
        const clamped = clampPan(transformRef.current.scale, g.from.x + g.dx, g.from.y + g.dy)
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
      applyTransform(zoomAt(activePinch.start, activePinch.start.scale * (dist / activePinch.startDist), activePinch.startMid, mid))
      return
    }
    const g = single.current
    if (!g || g.pointerId !== e.pointerId) return
    g.dx = e.clientX - g.x
    g.dy = e.clientY - g.y
    if (Math.hypot(g.dx, g.dy) >= TAP_SLOP_PX) clearHold()
    const cur = transformRef.current
    if (cur.scale > MIN_SCALE) {
      const clamped = clampPan(cur.scale, g.from.x + g.dx, g.from.y + g.dy)
      applyTransform({ scale: cur.scale, x: clamped.x, y: clamped.y })
    }
  }

  const finish = (e: PointerEvent<HTMLDivElement>, cancelled: boolean) => {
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
        if (transformRef.current.scale <= RESET_EPSILON) applyTransform(IDENTITY)
        pinch.current = null
        const [remId, remPos] = Array.from(pointers.current.entries())[0]!
        const cur = transformRef.current
        single.current = { pointerId: remId, x: remPos.x, y: remPos.y, dx: 0, dy: 0, from: { x: cur.x, y: cur.y }, wasPinch: true }
        setInteracting(cur.scale > MIN_SCALE)
      }
      return
    }
    const g = single.current
    single.current = null
    pinch.current = null
    setInteracting(false)
    if (transformRef.current.scale <= RESET_EPSILON) applyTransform(IDENTITY)
    if (cancelled || !g || g.wasPinch || e.pointerType !== 'touch') return
    if (Math.abs(g.dx) < TAP_SLOP_PX && Math.abs(g.dy) < TAP_SLOP_PX) {
      const now = Date.now()
      const dist = Math.hypot(e.clientX - lastTap.current.x, e.clientY - lastTap.current.y)
      if (now - lastTap.current.time < DOUBLE_TAP_MS && dist < DOUBLE_TAP_DIST_PX) {
        lastTap.current.time = Number.NEGATIVE_INFINITY
        lastTouchToggle.current = now
        if (transformRef.current.scale > MIN_SCALE) applyTransform(IDENTITY)
        else applyTransform(zoomAt(IDENTITY, DOUBLE_TAP_SCALE, { x: e.clientX, y: e.clientY }, { x: e.clientX, y: e.clientY }))
      } else {
        lastTap.current = { time: now, x: e.clientX, y: e.clientY }
      }
    }
  }

  const onDoubleClick = (e: MouseEvent<HTMLDivElement>) => {
    if (Date.now() - lastTouchToggle.current < TOUCH_DBLCLICK_SUPPRESS_MS) return
    if (transformRef.current.scale > MIN_SCALE) applyTransform(IDENTITY)
    else applyTransform(zoomAt(IDENTITY, DOUBLE_TAP_SCALE, { x: e.clientX, y: e.clientY }, { x: e.clientX, y: e.clientY }))
  }

  const stageHeightClass = fullscreen ? 'min-h-0 flex-1' : 'max-h-[62dvh] min-h-0 flex-1 group-data-[sized=true]/dialog:max-h-none'
  const imgHeightClass = fullscreen ? 'max-h-full' : 'max-h-[62dvh] group-data-[sized=true]/dialog:max-h-full'

  return (
    <div className={cn('relative flex min-h-0 w-full flex-1 flex-col items-center gap-2', hidden && 'hidden')}>
      <div className="flex shrink-0 items-center gap-1">
        <Button
          size="icon-sm"
          variant="secondary"
          aria-label="Zoom out"
          disabled={transform.scale <= MIN_SCALE}
          onClick={() => setZoom(transform.scale - STEP)}
        >
          <ZoomOut aria-hidden />
        </Button>
        <span className={`${ink.meta} ${ink.count} min-w-12 text-center`} data-testid="zoom-level">
          {Math.round(transform.scale * 100)}%
        </span>
        <Button
          size="icon-sm"
          variant="secondary"
          aria-label="Zoom in"
          disabled={transform.scale >= MAX_SCALE}
          onClick={() => setZoom(transform.scale + STEP)}
        >
          <ZoomIn aria-hidden />
        </Button>
        {transform.scale > MIN_SCALE ? (
          <Button size="icon-sm" variant="ghost" aria-label="Reset zoom" onClick={() => setZoom(MIN_SCALE)}>
            <RotateCcw aria-hidden />
          </Button>
        ) : null}
      </div>
      <div
        ref={setStageRef}
        data-testid="zoom-stage"
        className={cn(
          look.frame,
          stageHeightClass,
          'flex w-full touch-none items-center justify-center overflow-hidden bg-surface-muted select-none',
          transform.scale > MIN_SCALE ? 'cursor-grab active:cursor-grabbing' : 'cursor-zoom-in',
        )}
        onDoubleClick={onDoubleClick}
        onContextMenu={(e) => {
          if (holdTimer.current !== undefined || held.current) e.preventDefault()
        }}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={(e) => finish(e, false)}
        onPointerCancel={(e) => finish(e, true)}
        onLostPointerCapture={(e) => finish(e, true)}
      >
        <img
          ref={img}
          src={src}
          alt={alt}
          draggable={false}
          className={cn(
            imgHeightClass,
            'block max-w-full object-contain [-webkit-touch-callout:none]',
            !interacting && 'transition-transform duration-150 motion-reduce:transition-none',
          )}
          style={{ transform: `translate3d(${transform.x}px, ${transform.y}px, 0) scale(${transform.scale})` }}
        />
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
            <Button
              variant="primary"
              className="w-full"
              onClick={() => {
                setSaveOpen(false)
                const ready = preparedFile.current
                if (ready) return void saveImageFile(ready, src, alt)
                void prepareImageFile(src, alt).then((f) => saveImageFile(f, src, alt))
              }}
            >
              <Download aria-hidden /> Save image
            </Button>
            <Button variant="secondary" className="w-full" onClick={() => setSaveOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
