import { useEffect, useRef, type PointerEvent, type RefObject } from 'react'
import { cn } from '@/lib/cn'

const MIN_W = 360
const MIN_H = 280
const MARGIN = 24

export interface DialogSize {
  width: number
  height: number
}

interface EdgeSpec {
  dir: 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw'
  x: -1 | 0 | 1
  y: -1 | 0 | 1
  cursor: string
  className: string
}

const EDGES: readonly EdgeSpec[] = [
  { dir: 'n', x: 0, y: -1, cursor: 'ns-resize', className: 'inset-x-3 -top-1 h-2 cursor-ns-resize' },
  { dir: 's', x: 0, y: 1, cursor: 'ns-resize', className: 'inset-x-3 -bottom-1 h-2 cursor-ns-resize' },
  { dir: 'e', x: 1, y: 0, cursor: 'ew-resize', className: 'inset-y-3 -right-1 w-2 cursor-ew-resize' },
  { dir: 'w', x: -1, y: 0, cursor: 'ew-resize', className: 'inset-y-3 -left-1 w-2 cursor-ew-resize' },
  { dir: 'nw', x: -1, y: -1, cursor: 'nwse-resize', className: '-top-1 -left-1 size-3.5 cursor-nwse-resize' },
  { dir: 'ne', x: 1, y: -1, cursor: 'nesw-resize', className: '-top-1 -right-1 size-3.5 cursor-nesw-resize' },
  { dir: 'sw', x: -1, y: 1, cursor: 'nesw-resize', className: '-bottom-1 -left-1 size-3.5 cursor-nesw-resize' },
  { dir: 'se', x: 1, y: 1, cursor: 'nwse-resize', className: '-right-1 -bottom-1 size-4 cursor-nwse-resize' },
]

function clamp(value: number, min: number, max: number): number {
  return Math.round(Math.min(Math.max(value, min), Math.max(min, max)))
}

/** Eight invisible edge/corner drag handles (plus a subtle bottom-right grip) for freely resizing a centered
 *  dialog from `sm` up. Symmetric 2× delta keeps the dragged edge glued to the pointer; Esc cancels an active
 *  drag without closing the dialog; double-click resets. */
export function DialogResizeHandles({
  target,
  currentSize,
  onResize,
  onReset,
  onResizingChange,
}: {
  target: RefObject<HTMLDivElement | null>
  currentSize: DialogSize | null
  onResize: (size: DialogSize | null) => void
  onReset: () => void
  onResizingChange: (active: boolean) => void
}) {
  const cleanupRef = useRef<(() => void) | null>(null)
  const callbacksRef = useRef({ onResize, onResizingChange })
  useEffect(() => {
    callbacksRef.current = { onResize, onResizingChange }
  })

  useEffect(() => () => cleanupRef.current?.(), [])

  const startDrag = (edge: EdgeSpec, e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const el = target.current
    if (!el) return
    e.preventDefault()
    e.stopPropagation()

    const rect = el.getBoundingClientRect()
    const startX = e.clientX
    const startY = e.clientY
    const startW = rect.width || 640
    const startH = rect.height || 480
    const initialSize = currentSize
    const pointerId = e.pointerId
    const prevCursor = document.body.style.cursor
    const prevSelect = document.body.style.userSelect

    const onMove = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId !== pointerId) return
      const maxW = Math.max(MIN_W, window.innerWidth - MARGIN)
      const maxH = Math.max(MIN_H, window.innerHeight - MARGIN)
      const nextW = edge.x !== 0 ? clamp(startW + (ev.clientX - startX) * edge.x * 2, MIN_W, maxW) : Math.round(startW)
      const nextH = edge.y !== 0 ? clamp(startH + (ev.clientY - startY) * edge.y * 2, MIN_H, maxH) : Math.round(startH)
      callbacksRef.current.onResize({ width: nextW, height: nextH })
    }

    const stop = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onEnd)
      window.removeEventListener('pointercancel', onEnd)
      window.removeEventListener('blur', stop)
      window.removeEventListener('keydown', onKeyDown, true)
      document.body.style.cursor = prevCursor
      document.body.style.userSelect = prevSelect
      cleanupRef.current = null
      callbacksRef.current.onResizingChange(false)
    }

    const onEnd = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId !== pointerId) return
      stop()
    }

    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      ev.stopPropagation()
      callbacksRef.current.onResize(initialSize)
      stop()
    }

    cleanupRef.current?.()
    cleanupRef.current = stop
    document.body.style.cursor = edge.cursor
    document.body.style.userSelect = 'none'
    callbacksRef.current.onResizingChange(true)
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onEnd)
    window.addEventListener('pointercancel', onEnd)
    window.addEventListener('blur', stop)
    window.addEventListener('keydown', onKeyDown, true)
  }

  return (
    <>
      {EDGES.map((edge) => (
        <div
          key={edge.dir}
          data-resize-handle={edge.dir}
          aria-hidden
          title="Drag to resize · Double-click to reset"
          onPointerDown={(e) => startDrag(edge, e)}
          onDoubleClick={onReset}
          className={cn('absolute z-30 hidden touch-none select-none sm:block', edge.className)}
        >
          {edge.dir === 'se' ? (
            <span className="pointer-events-none absolute right-1.5 bottom-1.5 block size-2.5 border-r-2 border-b-2 border-fg-muted/45" />
          ) : null}
        </div>
      ))}
    </>
  )
}
