import type { LucideIcon } from 'lucide-react'
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { HOLD_MS, useHold } from './press'

/** How long a label opened by a held finger stays open. */
export const CHIP_OPEN_MS = 2500

/**
 * A small mark in a row (16 px, muted) that says what it means by growing in place into a capsule with its
 * words: while a mouse points at it or the keyboard focuses it, or after a finger holds it (`HOLD_MS`; it
 * closes again after `CHIP_OPEN_MS`). The hold is the chip's: the click it ends with and the long-press menu
 * the browser would open go no further (a row's link, its menu); a plain tap or click is the row's. It is
 * part of the row's text for screen readers (`role="img"`, named by its label). The capsule grows with a
 * spring (`ease-spring`), at once under reduced motion. `icon` is drawn at 16 px; `mark` stands in for it (a
 * mask icon).
 */
export function IconChip({
  icon: Icon,
  mark,
  label,
  detail,
}: {
  icon?: LucideIcon
  mark?: ReactNode
  label: string
  /** More than the label holds, on hover (a tooltip). */
  detail?: string
}) {
  const [held, setHeld] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  const hold = useHold(HOLD_MS, () => {
    setHeld(true)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setHeld(false), CHIP_OPEN_MS)
  })
  const swallow = (e: MouseEvent) => {
    if (!hold.held()) return
    e.preventDefault()
    e.stopPropagation()
  }
  return (
    <span
      role="img"
      aria-label={label}
      title={detail}
      tabIndex={0}
      data-icon-chip=""
      data-open={held ? '' : undefined}
      className={cn(
        'group/chip inline-flex h-5 shrink-0 items-center rounded-sm px-0.5 text-fg-muted outline-none select-none [-webkit-touch-callout:none] [&_svg]:size-4 [&_svg]:shrink-0',
        'transition-[padding,background-color,box-shadow] duration-400 ease-spring motion-reduce:transition-none',
        'hover:bg-surface hover:px-1.5 hover:ring-1 hover:ring-border focus-visible:bg-surface focus-visible:px-1.5 focus-visible:ring-1 focus-visible:ring-accent data-open:bg-surface data-open:px-1.5 data-open:ring-1 data-open:ring-border',
      )}
      {...hold.props}
      onClickCapture={swallow}
      onContextMenu={(e) => {
        if (!hold.held()) return
        e.preventDefault() // the browser's long-press menu, and the row's
        e.stopPropagation()
      }}
      onPointerDown={(e) => {
        hold.release()
        hold.props.onPointerDown(e)
      }}
    >
      {Icon ? <Icon aria-hidden /> : <span className="inline-flex size-4 shrink-0">{mark}</span>}
      <span
        aria-hidden
        className={cn(
          'inline-block max-w-0 overflow-hidden text-xs font-medium whitespace-nowrap text-fg opacity-0',
          'transition-[max-width,opacity,margin] duration-400 ease-spring motion-reduce:transition-none',
          'group-hover/chip:ml-1 group-hover/chip:max-w-56 group-hover/chip:opacity-100 group-focus-visible/chip:ml-1 group-focus-visible/chip:max-w-56 group-focus-visible/chip:opacity-100 group-data-open/chip:ml-1 group-data-open/chip:max-w-56 group-data-open/chip:opacity-100',
        )}
      >
        {label}
      </span>
    </span>
  )
}

/** A short word set off beside a name with a 12 px icon before it (the device a session runs on): 20 px
 *  high, slightly rounded, quiet. Not `look.tag`: that one is a bare word, rounder, and its height is its
 *  text's. */
export function IconTag({ icon: Icon, children, label }: { icon: LucideIcon; children: ReactNode; label?: string }) {
  return (
    <span
      title={label}
      className="inline-flex h-5 max-w-32 min-w-0 shrink-0 items-center gap-1 rounded-sm bg-surface-muted px-1.5 group-hover/row:bg-border group-focus-visible/row:bg-border text-xs font-medium text-fg-muted [&_svg]:size-3 [&_svg]:shrink-0"
    >
      <Icon aria-hidden />
      <span className="min-w-0 truncate">{children}</span>
    </span>
  )
}
