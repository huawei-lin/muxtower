import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import { cn } from '@/lib/cn'
import { clampPaneWidth, paneDrag } from '@/lib/layout-prefs'

const KEY_STEP = 16
const KEY_STEP_LARGE = 48

interface DragState {
  pointerId: number
  startX: number
  startWidth: number
  currentWidth: number
  previousInlineWidth: string
  previousCursor: string
  previousUserSelect: string
  moved: boolean
  onMove: (e: globalThis.PointerEvent) => void
  onUp: (e: globalThis.PointerEvent) => void
  onCancel: (e: globalThis.PointerEvent) => void
  onKeyDown: (e: globalThis.KeyboardEvent) => void
  onBlur: () => void
  onUnmount: () => void
}

export interface ResizeHandleProps {
  /** The pane whose edge this handle drags; its `style.width` updates directly during drag. */
  target: RefObject<HTMLElement | null>
  /** Accessible name for the separator (e.g. "Resize navigation sidebar"). */
  label: string
  /** Saved width in px, or `null` while using the responsive default. */
  value: number | null
  min: number
  max: number
  /** Space for the other panes. Pass their shared container through a display: contents wrapper. */
  container?: RefObject<HTMLElement | null>
  reserve?: number
  /** Called once a drag ends (if moved) or a keyboard step adjusts the width. */
  onCommit: (width: number) => void
  /** Called on double-click or Home to return to the responsive default width. */
  onReset: () => void
  className?: string
}

function limit(parent: HTMLElement | null | undefined, min: number, max: number, reserve: number) {
  const width = parent?.getBoundingClientRect().width
  return width ? Math.max(min, Math.min(max, Math.floor(width - reserve))) : max
}

/**
 * A vertical drag handle overlaid on the border of a resizable pane: invisible at rest on fine pointers
 * (the pane's own border stays untouched and adjacent panes sit flush with zero gap), softly highlighted
 * on hover, and given a touch-sized target with a subtle centered grip on coarse pointers.
 * Tracks pointer movement on `window` for reliable mouse and touch dragging, updates the pane's width
 * directly without re-rendering the app shell on every frame, and commits once on release. Double-click or
 * Home resets.
 */
export function ResizeHandle({ target, label, container, value, min, max, reserve = 0, onCommit, onReset, className }: ResizeHandleProps) {
  const handleRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<DragState | null>(null)
  const [dragging, setDragging] = useState(false)
  // Announce the actual layout even when using responsive defaults or a clamped preference.
  useEffect(() => {
    const pane = target.current
    const handle = handleRef.current
    if (!pane || !handle) return
    const parent = container?.current ?? pane.parentElement
    const sync = () => {
      handle.setAttribute('aria-valuemax', String(limit(parent, min, max, reserve)))
      handle.setAttribute('aria-valuenow', String(Math.round(pane.getBoundingClientRect().width)))
    }
    sync()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(sync)
    observer.observe(pane)
    if (parent) observer.observe(parent)
    return () => observer.disconnect()
  }, [target, container, min, max, reserve, value])

  const ceilingNow = () => limit(container?.current ?? target.current?.parentElement, min, max, reserve)
  const finishDrag = (commit: boolean, unmount = false) => {
    const drag = dragRef.current
    if (!drag) return
    dragRef.current = null
    window.removeEventListener('pointermove', drag.onMove)
    window.removeEventListener('pointerup', drag.onUp)
    window.removeEventListener('pointercancel', drag.onCancel)
    window.removeEventListener('keydown', drag.onKeyDown, true)
    window.removeEventListener('blur', drag.onBlur)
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
    paneDrag.setState(false)
    if (commit && drag.moved) {
      // The container may have shrunk since the last move, even without a new pointer event.
      const width = clampPaneWidth(drag.currentWidth, min, ceilingNow())
      // React skips the style update when the saved value hasn't changed.
      if (el && width === value) el.style.setProperty('width', drag.previousInlineWidth)
      onCommit(width)
    } else {
      el?.style.setProperty('width', unmount ? '' : drag.previousInlineWidth)
      if (el) handle?.setAttribute('aria-valuenow', String(Math.round(el.getBoundingClientRect().width)))
    }
  }

  // Restore body styles and window listeners if the pane undocks mid-drag.
  useEffect(() => () => dragRef.current?.onUnmount(), [])

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (paneDrag.getState() || (e.isPrimary === false && e.pointerType === 'touch')) return
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const el = target.current
    if (!el) return
    e.preventDefault()
    e.stopPropagation()
    const startWidth = el.getBoundingClientRect().width
    const pointerId = e.pointerId

    const onMove = (ev: globalThis.PointerEvent) => {
      const drag = dragRef.current
      const node = target.current
      if (!drag || !node || ev.pointerId !== drag.pointerId) return
      const dx = ev.clientX - drag.startX
      if (!drag.moved && Math.abs(dx) < 1) return
      drag.moved = true
      const next = clampPaneWidth(drag.startWidth + dx, min, ceilingNow())
      drag.currentWidth = next
      node.style.setProperty('width', `${next}px`)
      handleRef.current?.setAttribute('aria-valuenow', String(next))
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
      // The composer keeps focus during a drag. Its key pad would send Escape to the agent.
      ev.preventDefault()
      ev.stopImmediatePropagation()
      finishDrag(false)
    }

    dragRef.current = {
      pointerId,
      startX: e.clientX,
      startWidth,
      currentWidth: startWidth,
      previousInlineWidth: el.style.width,
      previousCursor: document.body.style.cursor,
      previousUserSelect: document.body.style.userSelect,
      moved: false,
      onMove,
      onUp,
      onCancel,
      onKeyDown: onEscape,
      onBlur: () => finishDrag(false),
      onUnmount: () => finishDrag(false, true),
    }
    paneDrag.setState(true)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onCancel)
    window.addEventListener('keydown', onEscape, true)
    window.addEventListener('blur', dragRef.current.onBlur)
    try {
      e.currentTarget.setPointerCapture?.(pointerId)
    } catch {
      // Window listeners above still track the drag if pointer capture is unavailable.
    }
    setDragging(true)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (paneDrag.getState()) return
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      const step = e.shiftKey ? KEY_STEP_LARGE : KEY_STEP
      const dir = e.key === 'ArrowRight' ? 1 : -1
      const base = Math.round(target.current?.getBoundingClientRect().width || value || min)
      const next = clampPaneWidth(base + dir * step, min, ceilingNow())
      if (next !== base) onCommit(next)
    } else if (e.key === 'Home') {
      e.preventDefault()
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
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      className={cn(
        'group absolute inset-y-0 -right-1 z-20 flex w-2 cursor-col-resize touch-none items-stretch justify-center select-none focus-visible:outline-none',
        // Only the grip gets a wider hit area. Leave controls beside the ends of the divider usable.
        'pointer-coarse:before:absolute pointer-coarse:before:top-1/2 pointer-coarse:before:h-10 pointer-coarse:before:w-6 pointer-coarse:before:-translate-y-1/2',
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
