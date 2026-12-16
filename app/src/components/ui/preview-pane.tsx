import { X } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'

const MIN_WIDTH = 320
const MIN_MAIN_WIDTH = 360
const KEY_STEP = 24
const KEY_STEP_LARGE = 64

function clamp(value: number, min: number, max: number): number {
  return Math.round(Math.min(Math.max(value, min), Math.max(min, max)))
}

/** Right-docked resizable side pane for reading linked artifacts alongside the conversation: drags from its
 *  left border (Esc cancels a drag, double-click or Home resets), disables iframe pointer events during drag,
 *  and marks `group/dialog` + `data-sized="true"` so full-height previews fill the pane cleanly. */
export function PreviewPane({
  title,
  description,
  headerActions,
  width,
  onWidthChange,
  scrollTop = 0,
  scrollReady = true,
  onScrollTopChange,
  onClose,
  children,
}: {
  title: string
  description?: string
  headerActions?: ReactNode
  width: number | null
  onWidthChange: (width: number | null) => void
  /** Initial scroll offset to restore once `scrollReady` is true (e.g. returning to an open session tab). */
  scrollTop?: number
  scrollReady?: boolean
  onScrollTopChange?: (scrollTop: number) => void
  onClose: () => void
  children: ReactNode
}) {
  const paneRef = useRef<HTMLElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const restoredScroll = useRef(false)
  const cleanupRef = useRef<(() => void) | null>(null)
  const callbacksRef = useRef({ onWidthChange, onScrollTopChange })
  useEffect(() => {
    callbacksRef.current = { onWidthChange, onScrollTopChange }
  })
  const [resizing, setResizing] = useState(false)

  useEffect(() => () => cleanupRef.current?.(), [])

  useLayoutEffect(() => {
    const el = bodyRef.current
    if (!el || !scrollReady || restoredScroll.current) return
    restoredScroll.current = true
    if (scrollTop > 0) el.scrollTop = scrollTop
  }, [scrollReady, scrollTop])

  useEffect(() => {
    const el = bodyRef.current
    if (!el) return
    const onScroll = () => {
      if (!restoredScroll.current) return
      callbacksRef.current.onScrollTopChange?.(el.scrollTop)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => el.removeEventListener('scroll', onScroll)
  }, [])

  const maxWidthNow = () => {
    const parentW = paneRef.current?.parentElement?.getBoundingClientRect().width || window.innerWidth
    return Math.max(MIN_WIDTH, Math.floor(parentW - MIN_MAIN_WIDTH))
  }

  const startDrag = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const el = paneRef.current
    if (!el) return
    e.preventDefault()
    e.stopPropagation()

    const startX = e.clientX
    const startW = el.getBoundingClientRect().width || 540
    const initialWidth = width
    const pointerId = e.pointerId
    const prevCursor = document.body.style.cursor
    const prevSelect = document.body.style.userSelect

    const onMove = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId !== pointerId) return
      const next = clamp(startW + (startX - ev.clientX), MIN_WIDTH, maxWidthNow())
      callbacksRef.current.onWidthChange(next)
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
      setResizing(false)
    }

    const onEnd = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId !== pointerId) return
      stop()
    }

    const onKeyDown = (ev: globalThis.KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      ev.stopPropagation()
      callbacksRef.current.onWidthChange(initialWidth)
      stop()
    }

    cleanupRef.current?.()
    cleanupRef.current = stop
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    setResizing(true)
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onEnd)
    window.addEventListener('pointercancel', onEnd)
    window.addEventListener('blur', stop)
    window.addEventListener('keydown', onKeyDown, true)
  }

  const onHandleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      const step = e.shiftKey ? KEY_STEP_LARGE : KEY_STEP
      const dir = e.key === 'ArrowLeft' ? 1 : -1
      const base = width ?? Math.round(paneRef.current?.getBoundingClientRect().width ?? 540)
      onWidthChange(clamp(base + dir * step, MIN_WIDTH, maxWidthNow()))
    } else if (e.key === 'Home') {
      e.preventDefault()
      onWidthChange(null)
    }
  }

  return (
    <aside
      ref={paneRef}
      aria-label={title}
      data-component="file-preview-pane"
      data-sized="true"
      data-resizing={resizing ? 'true' : undefined}
      style={width !== null ? { width: `${width}px`, maxWidth: 'calc(100% - 16rem)' } : undefined}
      className="group/dialog relative flex h-full min-h-0 w-[min(36rem,46vw)] shrink-0 flex-col border-l border-border bg-surface"
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize preview pane"
        aria-valuemin={MIN_WIDTH}
        aria-valuenow={width ?? undefined}
        tabIndex={0}
        data-pane-resize="left"
        title="Drag to resize · Double-click to reset"
        onPointerDown={startDrag}
        onDoubleClick={() => onWidthChange(null)}
        onKeyDown={onHandleKeyDown}
        className="group pointer-coarse:w-6 pointer-coarse:-left-3 absolute inset-y-0 -left-1 z-20 flex w-2 cursor-col-resize touch-none items-stretch justify-center select-none focus-visible:outline-none"
      >
        <span
          aria-hidden
          className={cn(
            'h-full w-0.5 transition-colors',
            resizing ? 'bg-accent' : 'bg-transparent group-hover:bg-accent/50 group-focus-visible:bg-accent',
          )}
        />
      </div>
      <div className="flex shrink-0 items-start gap-3 border-b border-border px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-semibold text-fg">{title}</h2>
          {description ? <p className="mt-0.5 truncate text-xs text-fg-muted">{description}</p> : null}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {headerActions}
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-fg-muted hover:bg-surface-muted hover:text-fg"
            aria-label="Close"
            title="Close"
          >
            <X className="size-5" />
          </button>
        </div>
      </div>
      <div
        ref={bodyRef}
        data-preview-scroll="true"
        className={cn('min-h-0 flex-1 overflow-y-auto pt-3 pb-[env(safe-area-inset-bottom)]', resizing && 'pointer-events-none')}
      >
        {children}
      </div>
    </aside>
  )
}
