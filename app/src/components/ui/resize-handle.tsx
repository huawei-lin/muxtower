import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import { cn } from '@/lib/cn'
import { clampPaneWidth } from '@/lib/layout-prefs'

const KEY_STEP = 16
const KEY_STEP_LARGE = 48

interface DragState {
  pointerId: number
  startX: number
  startWidth: number
  currentWidth: number
  ceiling: number
  previousInlineWidth: string
  previousCursor: string
  previousUserSelect: string
  moved: boolean
  onMove: (e: globalThis.PointerEvent) => void
  onUp: (e: globalThis.PointerEvent) => void
  onCancel: (e: globalThis.PointerEvent) => void
  onKeyDown: (e: globalThis.KeyboardEvent) => void
}

export interface ResizeHandleProps {
  /** The pane whose edge this handle drags; its `style.width` updates directly during drag. */
  target: RefObject<HTMLElement | null>
  /** Accessible name for the separator (e.g. "Resize navigation sidebar"). */
  label: string
  /** Which vertical border of the pane is draggable: `'right'` for left panes, `'left'` for trailing panels. */
  edge?: 'right' | 'left'
  /** Saved width in px, or `null` while using the responsive default. */
  value: number | null
  min: number
  max: number
  /** Optional dynamic ceiling measured when a drag or key press begins (e.g. from the viewport). */
  maxWidth?: () => number
  /** Called live while dragging (`active = true`) and once when a drag finishes or cancels (`active = false`). */
  onResize?: (width: number, active: boolean) => void
  /** Called once a drag ends (if moved) or a keyboard step adjusts the width. */
  onCommit: (width: number) => void
  /** Called on double-click or Home to return to the responsive default width. */
  onReset: () => void
  className?: string
}

/**
 * A vertical drag handle overlaid on the border of a resizable pane: invisible at rest on fine pointers
 * (the pane's own border stays untouched and adjacent panes sit flush with zero gap), softly highlighted
 * on hover, and given a touch-sized target with a subtle centered grip on coarse pointers (phones, tablets).
 * Tracks pointer movement on `window` for reliable mouse and touch dragging, updates the pane's width
 * directly without re-rendering the app shell on every frame, and commits once on release. Double-click or
 * Home resets.
 */
export function ResizeHandle({
  target,
  label,
  edge = 'right',
  value,
  min,
  max,
  maxWidth,
  onResize,
  onCommit,
  onReset,
  className,
}: ResizeHandleProps) {
  const handleRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<DragState | null>(null)
  const callbacksRef = useRef({ onResize, onCommit, value })
  callbacksRef.current = { onResize, onCommit, value }
  const [dragging, setDragging] = useState(false)
  const sign = edge === 'left' ? -1 : 1

  const ceilingNow = () => Math.max(min, Math.min(max, maxWidth ? maxWidth() : max))

  const finishDrag = (commit: boolean, unmount = false) => {
    const drag = dragRef.current
    if (!drag) return
    dragRef.current = null
    window.removeEventListener('pointermove', drag.onMove)
    window.removeEventListener('pointerup', drag.onUp)
    window.removeEventListener('pointercancel', drag.onCancel)
    window.removeEventListener('keydown', drag.onKeyDown)
    document.body.style.cursor = drag.previousCursor
    document.body.style.userSelect = drag.previousUserSelect
    const handle = handleRef.current
    try {
      if (handle?.hasPointerCapture?.(drag.pointerId)) handle.releasePointerCapture(drag.pointerId)
    } catch {
      // Ignore if pointer capture was already released by the browser.
    }
    if (!unmount) setDragging(false)
    const el = target.current
    const { onResize: notifyResize, onCommit: commitWidth, value: savedValue } = callbacksRef.current
    if (commit && drag.moved) {
      // If the committed value matches the already-saved one, React won't rewrite `style.width`; restore
      // the responsive clamp expression so it isn't left pinned to a raw pixel string.
      if (el && drag.currentWidth === savedValue) el.style.width = drag.previousInlineWidth
      notifyResize?.(drag.currentWidth, false)
      commitWidth(drag.currentWidth)
    } else {
      if (el) el.style.width = drag.previousInlineWidth
      if (drag.moved) notifyResize?.(Math.round(drag.startWidth), false)
    }
  }

  // Restore body styles and window listeners if the pane undocks mid-drag.
  useEffect(() => () => finishDrag(false, true), [])

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (dragRef.current) return
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const el = target.current
    if (!el) return
    e.preventDefault()
    e.stopPropagation()
    const startWidth = el.getBoundingClientRect().width
    const ceiling = ceilingNow()
    const pointerId = e.pointerId

    const onMove = (ev: globalThis.PointerEvent) => {
      const drag = dragRef.current
      const node = target.current
      if (!drag || !node || ev.pointerId !== drag.pointerId) return
      const dx = (ev.clientX - drag.startX) * sign
      if (!drag.moved && Math.abs(dx) < 1) return
      drag.moved = true
      const next = clampPaneWidth(drag.startWidth + dx, min, drag.ceiling)
      drag.currentWidth = next
      node.style.width = `${next}px`
      handleRef.current?.setAttribute('aria-valuenow', String(next))
      callbacksRef.current.onResize?.(next, true)
    }

    const onUp = (ev: globalThis.PointerEvent) => {
      if (dragRef.current?.pointerId !== ev.pointerId) return
      finishDrag(true)
    }

    const onCancel = (ev: globalThis.PointerEvent) => {
      if (dragRef.current?.pointerId !== ev.pointerId) return
      finishDrag(false)
    }

    const onEscape = (ev: globalThis.KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      finishDrag(false)
    }

    dragRef.current = {
      pointerId,
      startX: e.clientX,
      startWidth,
      currentWidth: clampPaneWidth(startWidth, min, ceiling),
      ceiling,
      previousInlineWidth: el.style.width,
      previousCursor: document.body.style.cursor,
      previousUserSelect: document.body.style.userSelect,
      moved: false,
      onMove,
      onUp,
      onCancel,
      onKeyDown: onEscape,
    }
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onCancel)
    window.addEventListener('keydown', onEscape)
    try {
      e.currentTarget.setPointerCapture?.(pointerId)
    } catch {
      // Window listeners above still track the drag if pointer capture is unavailable.
    }
    setDragging(true)
  }

  const onDoubleClick = () => {
    if (target.current) target.current.style.width = ''
    onReset()
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      const step = e.shiftKey ? KEY_STEP_LARGE : KEY_STEP
      const dir = (e.key === 'ArrowRight' ? 1 : -1) * sign
      const base = value ?? Math.round(target.current?.getBoundingClientRect().width ?? min)
      const next = clampPaneWidth(base + dir * step, min, ceilingNow())
      onCommit(next)
    } else if (e.key === 'Home') {
      e.preventDefault()
      if (target.current) target.current.style.width = ''
      onReset()
    }
  }

  return (
    <div
      ref={handleRef}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={value ?? undefined}
      tabIndex={0}
      title="Drag to resize · Double-click to reset"
      data-own-swipe=""
      data-dragging={dragging ? 'true' : undefined}
      onPointerDown={onPointerDown}
      onDoubleClick={onDoubleClick}
      onKeyDown={onKeyDown}
      className={cn(
        'group pointer-coarse:w-6 absolute inset-y-0 z-20 flex w-2 cursor-col-resize touch-none items-stretch justify-center select-none focus-visible:outline-none',
        edge === 'left' ? 'pointer-coarse:-left-3 -left-1' : 'pointer-coarse:-right-3 -right-1',
        className,
      )}
    >
      <span
        aria-hidden
        className={cn(
          'h-full w-0.5 transition-colors',
          dragging ? 'bg-accent' : 'bg-transparent group-hover:bg-accent/50 group-focus-visible:bg-accent',
        )}
      />
      <span
        aria-hidden
        className={cn(
          'pointer-coarse:block pointer-events-none absolute top-1/2 hidden h-10 w-1 -translate-y-1/2 rounded-full transition-colors',
          dragging ? 'bg-accent' : 'bg-fg-muted/40',
        )}
      />
    </div>
  )
}
