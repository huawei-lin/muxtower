import { ChevronLeft, PanelLeft } from 'lucide-react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { focusRing } from './styles'

/** A layout drawn as itself, in an icon's box: a window with `panes` columns, the first ones narrow (a
 *  sidebar, a list) and the last the widest (what they are beside). */
export function LayoutGlyph({ panes, label, className }: { panes: 1 | 2 | 3; label?: string; className?: string }) {
  const lines = panes === 3 ? [7, 12] : panes === 2 ? [10] : []
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={cn('size-4 shrink-0', className)}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {label ? <title>{label}</title> : null}
      <rect x="3" y="4" width="18" height="16" rx="2" />
      {lines.map((x) => (
        <path key={x} d={`M${x} 4v16`} />
      ))}
    </svg>
  )
}

export interface LayoutOption<T extends string> {
  value: T
  label: string
  panes: 1 | 2 | 3
}

/** Which panes stand side by side: a segment per layout, each drawn as the layout it gives, the current
 *  one filled (in both themes, not just outlined), each named and with its name as a tooltip. Picking the
 *  current one again does nothing. `compact`: its size in a pane's header, beside the panel-left. */
export function LayoutSwitch<T extends string>({
  value,
  options,
  onChange,
  compact = false,
  className,
}: {
  value: T
  options: LayoutOption<T>[]
  onChange: (value: T) => void
  compact?: boolean
  className?: string
}) {
  return (
    <div
      role="radiogroup"
      aria-label="Layout"
      data-component="layout switch"
      className={cn('flex shrink-0 gap-0.5 rounded-md border border-border bg-surface p-0.5', className)}
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          aria-label={o.label}
          title={o.label}
          onClick={() => o.value !== value && onChange(o.value)}
          className={cn(
            `flex h-6 ${compact ? 'w-6' : 'w-7'} items-center justify-center rounded-sm transition-colors select-none ${focusRing}`,
            o.value === value ? 'bg-fg text-bg' : 'text-fg-muted hover:bg-surface-muted hover:text-fg',
          )}
        >
          <LayoutGlyph panes={o.panes} className="size-3.5" />
        </button>
      ))}
    </div>
  )
}

/** How the panel-left is drawn: `panel`, the panel-left glyph; `back`, on a phone where the list is one
 *  level up, a back chevron ("back to the list, N waiting"), drawn a step larger. */
const PANES_VARIANT = { panel: { Icon: PanelLeft, icon: '' }, back: { Icon: ChevronLeft, icon: '[&_svg]:size-5' } } as const
/** Its target: `sm` 32 px (beside the switch), `md` 40 px, touch-sized (a header's lead zone). */
const PANES_SIZE = { sm: 'icon-sm', md: 'icon' } as const

/** Shows the panes the layout hides (the one drawer): a panel-left at the top-left of the leftmost pane
 *  showing. Carries how many need the owner (`count`) as a number on its top-right corner, or a dot there
 *  when something else wants a look; either ringed in the header's ground, so it reads as the button's, not
 *  as the state of what is beside it. */
export function ShowPanesButton({
  label,
  count = 0,
  alert = false,
  expanded,
  variant = 'panel',
  size = 'sm',
  onClick,
}: {
  label: string
  count?: number
  alert?: boolean
  expanded?: boolean
  variant?: keyof typeof PANES_VARIANT
  size?: keyof typeof PANES_SIZE
  onClick: () => void
}) {
  const { Icon, icon } = PANES_VARIANT[variant]
  return (
    <Button
      variant="ghost"
      size={PANES_SIZE[size]}
      aria-label={label}
      title={label}
      aria-expanded={expanded}
      data-badge={count > 0 ? 'count' : alert ? 'dot' : undefined}
      onClick={onClick}
      className={cn('relative', icon)}
    >
      <Icon />
      {count > 0 ? (
        <span
          aria-hidden
          data-component="attention badge"
          className="absolute top-0 right-0 min-w-4.5 rounded-full bg-state-permission px-1 text-center text-xs leading-4.5 font-semibold text-bg tabular-nums ring-2 ring-bg"
        >
          {count > 99 ? '99+' : count}
        </span>
      ) : alert ? (
        <span
          aria-hidden
          data-component="attention badge"
          className="absolute top-1 right-1 size-2.5 rounded-full bg-state-permission ring-2 ring-bg"
        />
      ) : null}
    </Button>
  )
}
