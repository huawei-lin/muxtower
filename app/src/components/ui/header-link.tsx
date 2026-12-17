import { Slottable } from '@radix-ui/react-slot'
import { cn } from '@/lib/cn'
import type { ComponentProps, ReactElement, ReactNode } from 'react'
import { Button, ICON_BUTTON_SIZE, type ButtonProps, type ControlSize } from './button'
import { CornerMark } from './indicators'
import { navActive } from './nav'

/** The glyph in a header's icon button, for each control size: always half the button (16 in 32, 20 in 40), so
 *  a corner mark centred on the glyph's top-right corner sits at the same place on every one (`CornerMark`). */
const HEADER_GLYPH = { sm: '[&_svg]:size-4', md: '[&_svg]:size-5' } as const satisfies Record<ControlSize, string>

/** An icon button in a pane's header: the one shape every header icon control has (the panel-left, Inbox,
 *  Daemons, List options, New session), so a row of them is one size, one glyph size and one gap apart (the
 *  row's). `size`: the control size, from `useControlSize` (`md`, 40 px, where the main pointer is a finger).
 *  A count or a dot on the glyph's corner (`CornerMark`). `link`: drawn as a link instead (the router's
 *  `Link`, given no children). `label` is its whole name, the count or the reason for the dot included. */
export function HeaderButton({
  icon,
  label,
  link,
  count = 0,
  alert = false,
  size = 'sm',
  className,
  ...props
}: Omit<ButtonProps, 'size' | 'variant' | 'asChild' | 'children'> & {
  icon: ReactNode
  label: string
  link?: ReactElement
  count?: number
  alert?: boolean
  size?: ControlSize
}) {
  return (
    <Button
      variant="ghost"
      size={ICON_BUTTON_SIZE[size]}
      aria-label={label}
      title={label}
      data-badge={count > 0 ? 'count' : alert ? 'dot' : undefined}
      data-header-control=""
      {...props}
      asChild={Boolean(link)}
      className={cn('relative', HEADER_GLYPH[size], className)}
    >
      {link ? <Slottable>{link}</Slottable> : null}
      {icon}
      <CornerMark count={count} alert={alert} />
    </Button>
  )
}

/** An icon link in a pane's header (`HeaderButton`): the page it goes to, marked while that page is open
 *  (`data-status="active"`, which the router sets with `aria-current`). */
export function HeaderLink({ className, ...props }: ComponentProps<typeof HeaderButton> & { link: ReactElement }) {
  return <HeaderButton {...props} className={cn(navActive, className)} />
}
