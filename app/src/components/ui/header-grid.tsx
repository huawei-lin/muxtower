import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'

/**
 * The grid a pane's header and the strips under it share, so everything left-aligned in them starts at one
 * of two x's: the lead zone's centre (the toggle, a strip's icon) and the title's left edge (both title lines,
 * a strip's text).
 *
 * With a lead zone (the layout hides the panes to the left): the header's first cell is the zone, a fixed
 * column (`ZONE_WIDTH`) holding only the control that shows them, ruled on its right for the header's full
 * height; the title starts `TITLE_INSET` past the rule. Without one, the title starts at the header's own
 * left padding, and a strip's icon there too, its text after it.
 *
 * The pane says which (`headerGridScope(zone)` on it): the strips read it from there (a `group` variant), so
 * no strip carries a number of its own. (Class names written out whole, so Tailwind finds them: the zone's
 * width and the title's inset are said again in the strip's classes.)
 */
const ZONE_WIDTH = 'w-12 sm:w-13' // 48 px on a phone, 52 px wider
const TITLE_INSET = 'pl-3'

/** On the pane whose header and strips share the grid: whether its header has the lead zone. */
export function headerGridScope(zone: boolean) {
  return { className: 'group/header-grid', 'data-lead-zone': zone ? '' : undefined } as const
}

/** The header's lead zone: the one control, centred, and the rule on its right, the header's full height. */
export function HeaderZone({ children }: { children: ReactNode }) {
  return (
    <div
      data-component="lead zone"
      className={cn(ZONE_WIDTH, 'flex shrink-0 items-center justify-center self-stretch border-r border-border')}
    >
      {children}
    </div>
  )
}

/** Where the title block starts: past the zone's rule, else at the header's left padding (`PaneHeader`). */
export const headerTitleInset = TITLE_INSET

/** A strip's icon cell: as wide as the zone and its icon centred there; else at the header's padding. */
const STRIP_ICON =
  'flex shrink-0 items-center self-stretch pr-2 pl-3 sm:pl-4 [&_svg]:size-3.5 ' +
  'group-data-[lead-zone]/header-grid:w-12 group-data-[lead-zone]/header-grid:justify-center group-data-[lead-zone]/header-grid:p-0 sm:group-data-[lead-zone]/header-grid:w-13'
/** Its text: on the title's left edge (with the zone), and the header's right padding. */
const STRIP_TEXT = 'min-w-0 flex-1 pr-3 sm:pr-4 group-data-[lead-zone]/header-grid:pl-3'

/**
 * A strip under a pane's header (a quiet note about the view: earlier output elsewhere, the conversation gone
 * to the background): ruled below, small quiet text, its icon and text on the header's grid. With `onClick`
 * the whole strip is the control, its `action` the word that says what it does. `wrap`: the text may take
 * more lines (a sentence that must be read whole); else it is cut with an ellipsis.
 */
export function HeaderStrip({
  icon,
  children,
  action,
  onClick,
  wrap = false,
  className,
  ...rest
}: {
  icon: ReactNode
  children: ReactNode
  action?: ReactNode
  onClick?: () => void
  wrap?: boolean
  className?: string
} & Omit<ComponentProps<'div'>, 'onClick' | 'children'>) {
  const body = (
    <>
      <span aria-hidden className={cn(STRIP_ICON, wrap && 'h-4 self-start')}>
        {icon}
      </span>
      <span className={cn(STRIP_TEXT, !wrap && 'truncate', action && 'pr-2 sm:pr-2')}>{children}</span>
      {action ? <span className="shrink-0 pr-3 text-accent sm:pr-4">{action}</span> : null}
    </>
  )
  const look = cn('flex w-full shrink-0 items-center border-b border-border bg-surface py-1.5 text-left text-xs text-fg-muted', className)
  return onClick ? (
    <Button variant="plain" onClick={onClick} className={cn(look, 'hover:text-fg')}>
      {body}
    </Button>
  ) : (
    <div className={look} {...rest}>
      {body}
    </div>
  )
}
