import type { LucideIcon } from 'lucide-react'
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { HOLD_MS, useHold } from './press'

/** How long a label opened by a held finger stays open. */
export const CHIP_OPEN_MS = 2500

/**
 * A small mark in a row (16 px, muted) that says what it means by growing into a capsule with its words
 * before it: while a mouse points at it, or after a finger holds it (it is no stop of its own: its row's
 * focus shows every mark of the row open, `MarkStrip`) (`HOLD_MS`; it
 * closes again after `CHIP_OPEN_MS`). The hold is the chip's: the click it ends with and the long-press menu
 * the browser would open go no further (a row's link, its menu); a plain tap or click is the row's. It is
 * part of the row's text for screen readers (`role="img"`, named by its label). In a `MarkStrip`, so it
 * grows over what is beside it instead of moving it. The capsule grows with a spring (`ease-spring`), at once under reduced motion. `icon` is drawn at 16 px; `mark` stands in for it (a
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
      data-icon-chip=""
      data-open={held ? '' : undefined}
      className={cn(
        'group/chip inline-flex h-5 min-w-0 shrink items-center rounded-sm px-0.5 text-fg-muted outline-none select-none [-webkit-touch-callout:none] [&_svg]:size-4 [&_svg]:shrink-0',
        'transition-[padding,background-color,box-shadow] duration-400 ease-spring motion-reduce:transition-none',
        'hover:bg-surface hover:px-1.5 hover:shadow-sm hover:ring-1 hover:ring-border data-open:bg-surface data-open:px-1.5 data-open:shadow-sm data-open:ring-1 data-open:ring-border',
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
      <span
        aria-hidden
        data-chip-label=""
        className={cn(
          'inline-block max-w-0 min-w-0 truncate text-xs font-medium text-fg opacity-0',
          'transition-[max-width,opacity,margin] duration-400 ease-spring motion-reduce:transition-none',
          'group-hover/chip:mr-1 group-hover/chip:max-w-56 group-hover/chip:opacity-100 group-data-open/chip:mr-1 group-data-open/chip:max-w-56 group-data-open/chip:opacity-100',
        )}
      >
        {label}
      </span>
      {Icon ? <Icon aria-hidden /> : <span className="inline-flex size-4 shrink-0">{mark}</span>}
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

/**
 * A row's marks at the end of a line (`IconChip`s, an `IconTag`), opening over the line instead of in it: the
 * line keeps their closed width (an unseen copy, kept closed), and the marks themselves stand over its end,
 * on the row's ground (`--row-ground`), so a mark opening grows to the left over the name and what is beside
 * it, and nothing under it moves; it leaves the name's first 5rem in view, its label cut with an ellipsis
 * past that. While the row has the keyboard's focus (`group/row`), every mark (`items`, in the strip's order)
 * shows in a small card under the line, over the lines below (they would not fit in one): one a line, its
 * icon and its words, the words a mouse gets one by one; `more` adds items of its own after them
 * (`MarkCardItem`s: what the row tells elsewhere, the avatar's tip).
 * Its parent is the line, `relative`.
 */
/** A mark as the keyboard's card says it: its icon and its words. */
export interface MarkItem {
  icon: LucideIcon
  label: string
}

/** One line of the keyboard's card: an icon and its words. */
export function MarkCardItem({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <span data-mark-item="" className="flex min-w-0 items-center gap-1.5 [&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-fg-muted">
      <Icon aria-hidden />
      <span className="truncate">{children}</span>
    </span>
  )
}

export function MarkStrip({ children, items, more }: { children: ReactNode; items: MarkItem[]; more?: ReactNode }) {
  return (
    <>
      <span
        aria-hidden
        inert
        data-mark-spacer=""
        className="invisible flex shrink-0 items-center gap-1 [&_[data-chip-label]]:hidden! [&_[data-icon-chip]]:px-0.5!"
      >
        {children}
      </span>
      <span
        data-mark-strip=""
        className="absolute inset-y-0 right-0 z-20 flex max-w-[calc(100%-5rem)] items-center justify-end gap-1 overflow-hidden bg-(--row-ground,var(--color-bg)) py-0.5 pl-1"
      >
        {children}
      </span>
      <span
        aria-hidden
        inert
        data-mark-card=""
        className="absolute top-full right-0 z-30 mt-1 hidden max-w-full flex-col gap-1 rounded-md bg-surface px-2 py-1.5 text-xs font-medium text-fg shadow-card ring-1 ring-border group-focus-visible/row:flex"
      >
        {items.map(({ icon, label }) => (
          <MarkCardItem key={label} icon={icon}>
            {label}
          </MarkCardItem>
        ))}
        {more}
      </span>
    </>
  )
}
