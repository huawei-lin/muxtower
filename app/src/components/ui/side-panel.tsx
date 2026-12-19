import { useEffect, useRef, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { escapeForPopup } from './dialog'
import { ResizeHandle } from './resize-handle'

export interface SidePanelResize {
  value: number | null
  min: number
  max: number
  /** CSS width expression when customised while docked beside the pane. */
  dockedCss: (width: number) => string
  /** CSS width expression when customised as an overlay drawer. */
  overlayCss: (width: number) => string
  /** Dynamic upper bound while docked (e.g. leaving room for the pane beside it). */
  dockedMaxWidth?: (panel: HTMLElement) => number
  /** Dynamic upper bound as an overlay drawer. */
  overlayMaxWidth?: () => number
  onCommit: (width: number) => void
  onReset: () => void
}

/**
 * A trailing side panel: docked inline beside the current pane on wide viewports (`docked`), or sliding
 * over it from the right edge with a scrim on phones and narrow screens. Escape closes the overlay form
 * (leaving docked panels alone, unless a popup inside consumes it first). When `resize` is provided, its
 * left border drags to resize (with double-click / Home reset).
 */
export function SidePanel({
  open,
  docked,
  onOpenChange,
  label,
  resize,
  className,
  children,
}: {
  open: boolean
  docked: boolean
  onOpenChange: (open: boolean) => void
  label: string
  resize?: SidePanelResize
  className?: string
  children: ReactNode
}) {
  const panelRef = useRef<HTMLElement>(null)

  useEffect(() => {
    if (!open || docked) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || escapeForPopup(e.target)) return
      if (document.querySelector('[role="menu"], [role="dialog"][data-state="open"]')) return
      onOpenChange(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, docked, onOpenChange])

  if (!open) return null

  const style =
    resize && resize.value !== null ? { width: docked ? resize.dockedCss(resize.value) : resize.overlayCss(resize.value) } : undefined

  const handle = resize ? (
    <ResizeHandle
      target={panelRef}
      edge="left"
      label={`Resize ${label.toLowerCase()}`}
      value={resize.value}
      min={resize.min}
      max={resize.max}
      maxWidth={() =>
        docked
          ? resize.dockedMaxWidth && panelRef.current
            ? resize.dockedMaxWidth(panelRef.current)
            : resize.max
          : resize.overlayMaxWidth
            ? resize.overlayMaxWidth()
            : resize.max
      }
      onCommit={resize.onCommit}
      onReset={resize.onReset}
    />
  ) : null

  if (docked) {
    return (
      <aside
        ref={panelRef}
        aria-label={label}
        data-component="side-chat"
        style={style}
        className={cn('relative flex h-full min-h-0 w-[min(24rem,40vw)] shrink-0 flex-col border-l border-border bg-bg', className)}
      >
        {handle}
        {children}
      </aside>
    )
  }

  return (
    <>
      <div aria-hidden onClick={() => onOpenChange(false)} className="fixed inset-0 z-40 bg-overlay" />
      <aside
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        data-drawer=""
        data-component="side-chat"
        style={style}
        className={cn(
          'fixed inset-y-0 right-0 z-50 flex w-[min(92vw,24rem)] flex-col border-l border-border bg-bg pt-[env(safe-area-inset-top)] shadow-card',
          className,
        )}
      >
        {handle}
        {children}
      </aside>
    </>
  )
}
