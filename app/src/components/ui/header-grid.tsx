import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'

/**
 * The grid a pane's header and the strips under it share, so everything left-aligned in them starts at one
 * of two x's: the lead zone's centre (the toggle, a strip's icon) and the title's left edge (both title lines,
 * a strip's text).
 *
 * With a lead zone (the layout hides the panes to the left): the header's first cell is the zone, a fixed
 * column holding only the control that shows them, ruled on its right for the header's full height; the title
 * starts a fixed inset past the rule. Without one, the title starts at the header's own left padding, and a
 * strip's icon there too, its text after it.
 *
 * Both measures are said once, as CSS variables set on the pane (`headerGridScope`): `--lead-zone`, the zone's
 * width (48 px on a phone, 52 px wider), and `--lead-inset`, the title's inset past it. The zone, the title
 * block and the strips all read them, and the strips read from there whether the header has a zone (a
 * `group` variant), so no strip carries a number of its own. A header with a zone sits in such a pane.
 */
const SCOPE =
  'group/header-grid [--lead-zone:calc(var(--spacing)*12)] sm:[--lead-zone:calc(var(--spacing)*13)] [--lead-inset:calc(var(--spacing)*3)]'

/** On the pane whose header and strips share the grid: the grid's measures, and whether its header has the
 *  lead zone. */
export function headerGridScope(zone: boolean) {
  return { className: SCOPE, 'data-lead-zone': zone ? '' : undefined } as const
}

/** The header's lead zone: the one control, centred, and the rule on its right, the header's full height. */
export function HeaderZone({ children }: { children: ReactNode }) {
  return (
    <div
      data-component="lead zone"
      className="flex w-(--lead-zone) shrink-0 items-center justify-center self-stretch border-r border-border"
    >
      {children}
    </div>
  )
}

/** Where the title block starts past the zone's rule (`PaneHeader` with a zone). */
export const headerTitleInset = 'pl-(--lead-inset)'

/** A strip's icon cell: as wide as the zone and its icon centred there; else at the header's padding. */
const STRIP_ICON =
  'flex shrink-0 items-center self-stretch pr-2 pl-3 sm:pl-4 [&_svg]:size-3.5 ' +
  'group-data-[lead-zone]/header-grid:w-(--lead-zone) group-data-[lead-zone]/header-grid:justify-center group-data-[lead-zone]/header-grid:p-0'
/** Its text: on the title's left edge (with the zone), and the header's right padding. */
const STRIP_TEXT = 'min-w-0 flex-1 pr-3 sm:pr-4 group-data-[lead-zone]/header-grid:pl-(--lead-inset)'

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
