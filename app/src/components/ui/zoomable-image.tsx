import { RotateCcw, ZoomIn, ZoomOut } from 'lucide-react'
import { useRef, useState, type PointerEvent } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { ink, look } from './intents'

const MIN_SCALE = 1
const MAX_SCALE = 4
const STEP = 0.5
const DOUBLE_CLICK_SCALE = 2

/** Zoomable and pannable image stage for in-app file previews: buttons to zoom in/out/reset (100%–400%),
 *  double-click to toggle 200% zoom, and drag to pan while zoomed. */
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
  const [scale, setScale] = useState(MIN_SCALE)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)
  const drag = useRef<{ pointerId: number; x: number; y: number; from: { x: number; y: number } } | null>(null)

  const setZoom = (next: number) => {
    const clamped = Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round(next * 100) / 100))
    setScale(clamped)
    if (clamped <= MIN_SCALE) setPan({ x: 0, y: 0 })
  }

  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (scale <= MIN_SCALE) return
    if (e.pointerType === 'mouse' && e.button !== 0) return
    e.preventDefault()
    e.currentTarget.setPointerCapture?.(e.pointerId)
    drag.current = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, from: pan }
    setDragging(true)
  }

  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (!d || d.pointerId !== e.pointerId) return
    setPan({ x: d.from.x + (e.clientX - d.x), y: d.from.y + (e.clientY - d.y) })
  }

  const up = (e: PointerEvent<HTMLDivElement>) => {
    if (!drag.current || drag.current.pointerId !== e.pointerId) return
    drag.current = null
    setDragging(false)
  }

  const stageHeightClass = fullscreen ? 'min-h-0 flex-1' : 'max-h-[62dvh] min-h-0 flex-1 group-data-[sized=true]/dialog:max-h-none'
  const imgHeightClass = fullscreen ? 'max-h-full' : 'max-h-[62dvh] group-data-[sized=true]/dialog:max-h-full'

  return (
    <div className={cn('flex min-h-0 w-full flex-1 flex-col items-center gap-2', hidden && 'hidden')}>
      <div className="flex shrink-0 items-center gap-1">
        <Button
          size="icon-sm"
          variant="secondary"
          aria-label="Zoom out"
          disabled={scale <= MIN_SCALE}
          onClick={() => setZoom(scale - STEP)}
        >
          <ZoomOut aria-hidden />
        </Button>
        <span className={`${ink.meta} ${ink.count} min-w-12 text-center`} data-testid="zoom-level">
          {Math.round(scale * 100)}%
        </span>
        <Button size="icon-sm" variant="secondary" aria-label="Zoom in" disabled={scale >= MAX_SCALE} onClick={() => setZoom(scale + STEP)}>
          <ZoomIn aria-hidden />
        </Button>
        {scale > MIN_SCALE ? (
          <Button size="icon-sm" variant="ghost" aria-label="Reset zoom" onClick={() => setZoom(MIN_SCALE)}>
            <RotateCcw aria-hidden />
          </Button>
        ) : null}
      </div>
      <div
        data-testid="zoom-stage"
        className={cn(
          look.frame,
          stageHeightClass,
          'flex w-full touch-none items-center justify-center overflow-hidden bg-surface-muted select-none',
          scale > MIN_SCALE ? 'cursor-grab active:cursor-grabbing' : 'cursor-zoom-in',
        )}
        onDoubleClick={() => setZoom(scale > MIN_SCALE ? MIN_SCALE : DOUBLE_CLICK_SCALE)}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
      >
        <img
          src={src}
          alt={alt}
          draggable={false}
          className={cn(
            imgHeightClass,
            'block max-w-full object-contain',
            !dragging && 'transition-transform duration-150 motion-reduce:transition-none',
          )}
          style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${scale})` }}
        />
      </div>
    </div>
  )
}
