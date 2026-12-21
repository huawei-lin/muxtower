import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { layoutWidth } from './layout-width'
import type { ControlSize } from './button'
import { focusRing } from './styles'

export interface SegmentedOption<T extends string> {
  value: T
  label: ReactNode
  /** Its tooltip (e.g. what it is, with its shortcut). */
  title?: string
}

const ITEM = 'flex items-center justify-center gap-1 rounded-sm px-2 whitespace-nowrap'
/** Its segments by the control size: `sm` 32 px high; `md` 40 px high and an icon's segment 40 wide (a touch
 *  target, where a header on a touch screen asks for one). */
const SIZE: Record<ControlSize, string> = { sm: 'h-8', md: 'h-10 px-3' }

/** A row of mutually exclusive choices (e.g. a list's view or a pane's mode). A label never leaves its
 *  segment: when the labels do not fit the row at the normal size (measured on an invisible copy, so it
 *  holds for any font and text size), the row takes a smaller one, and if even that is too wide, the
 *  segments keep their labels' width and the row scrolls sideways, keeping the chosen one in view. */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
  size = 'sm',
  className,
  ...aria
}: {
  value: T
  options: SegmentedOption<T>[]
  onChange: (value: T) => void
  size?: ControlSize
  className?: string
  'aria-label': string
}) {
  const root = useRef<HTMLDivElement>(null)
  const ghost = useRef<HTMLDivElement>(null)
  const [small, setSmall] = useState(false)

  useLayoutEffect(() => {
    const row = root.current
    const full = ghost.current
    if (!row || !full) return
    // Laid-out widths, unrounded (both include the same padding): a label a fraction of a pixel too wide is too wide.
    const check = () => setSmall(layoutWidth(full) > layoutWidth(row))
    check()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(check)
    observer.observe(row)
    observer.observe(full)
    return () => observer.disconnect()
  }, [])

  // A row that scrolls sideways shows the chosen segment whole, however it was chosen (a tap, or a form's Next).
  // Only sideways: the page around it never moves.
  useLayoutEffect(() => {
    const row = root.current
    const on = row?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')
    if (!row || !on) return
    const start = on.offsetLeft
    const end = start + on.offsetWidth
    if (start < row.scrollLeft) row.scrollLeft = start
    else if (end > row.scrollLeft + row.clientWidth) row.scrollLeft = end - row.clientWidth
  }, [value, small])

  return (
    <div
      role="radiogroup"
      ref={root}
      className={cn('relative flex gap-0.5 overflow-x-auto rounded-md bg-surface-muted p-0.5 [scrollbar-width:none]', className)}
      {...aria}
    >
      <div ref={ghost} aria-hidden className="pointer-events-none invisible absolute top-0 left-0 flex w-max gap-0.5 p-0.5">
        {options.map((option) => (
          <span key={option.value} className={cn(ITEM, SIZE[size], 'text-sm font-medium')}>
            {option.label}
          </span>
        ))}
      </div>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          aria-checked={option.value === value}
          title={option.title}
          onClick={() => onChange(option.value)}
          className={cn(
            ITEM,
            SIZE[size],
            `min-w-fit flex-1 text-fg-muted transition-colors select-none ${focusRing}`,
            small ? 'text-xs' : 'text-sm',
            option.value === value ? 'bg-surface font-medium text-fg shadow-card' : 'hover:text-fg',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
