import { Slottable } from '@radix-ui/react-slot'
import { cn } from '@/lib/cn'
import type { ComponentProps, ReactElement, ReactNode } from 'react'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from './button'
import { CornerMark } from './indicators'
import { navActive } from './nav'

/** An icon link in a pane's header, drawn as its icon buttons are: the page it goes to (`link`: the router's
 *  `Link`, given no children), marked while that page is open (`data-status="active"`, which the router sets
 *  with `aria-current`), with a count or a dot on its corner (`CornerMark`). `label` is its whole name, the
 *  count or the reason for the dot included. `size`: `md` where the main pointer is a finger. */
export function HeaderLink({
  link,
  icon,
  label,
  count = 0,
  alert = false,
  tone,
  size = 'sm',
}: {
  link: ReactElement
  icon: ReactNode
  label: string
  count?: number
  alert?: boolean
  tone?: ComponentProps<typeof CornerMark>['tone']
  size?: ControlSize
}) {
  return (
    <Button
      asChild
      variant="ghost"
      size={ICON_BUTTON_SIZE[size]}
      aria-label={label}
      title={label}
      data-badge={count > 0 ? 'count' : alert ? 'dot' : undefined}
      className={cn('relative', navActive)}
    >
      <Slottable>{link}</Slottable>
      {icon}
      <CornerMark count={count} alert={alert} tone={tone} />
    </Button>
  )
}
