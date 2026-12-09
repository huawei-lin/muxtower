import { useEffect, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { escapeForPopup } from './dialog'

/**
 * A trailing side panel: docked inline beside the current pane on wide viewports (`docked`), or sliding
 * over it from the right edge with a scrim on phones and narrow screens. Escape closes the overlay form
 * (leaving docked panels alone, unless a popup inside consumes it first).
 */
export function SidePanel({
  open,
  docked,
  onOpenChange,
  label,
  className,
  children,
}: {
  open: boolean
  docked: boolean
  onOpenChange: (open: boolean) => void
  label: string
  className?: string
  children: ReactNode
}) {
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

  if (docked) {
    return (
      <aside
        aria-label={label}
        data-component="side-chat"
        className={cn('flex h-full min-h-0 w-[min(24rem,40vw)] shrink-0 flex-col border-l border-border bg-bg', className)}
      >
        {children}
      </aside>
    )
  }

  return (
    <>
      <div aria-hidden onClick={() => onOpenChange(false)} className="fixed inset-0 z-40 bg-overlay" />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={label}
        data-drawer=""
        data-component="side-chat"
        className={cn('fixed inset-y-0 right-0 z-50 flex w-[min(92vw,24rem)] flex-col border-l border-border bg-bg shadow-card', className)}
      >
        {children}
      </aside>
    </>
  )
}
