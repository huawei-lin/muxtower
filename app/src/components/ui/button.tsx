import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import type { ButtonHTMLAttributes, Ref } from 'react'
import { cn } from '@/lib/cn'
import { focusRing } from './styles'

/** What every button has: focus, disabled, no text selection. */
const base = `select-none transition-colors ${focusRing} focus-visible:outline-offset-2 disabled:pointer-events-none disabled:opacity-50`

/**
 * A small button's hit box on a touch screen (`TOUCH_QUERY`, whatever its width): an invisible box centred on it, 40 px
 * high and at least 40 px wide (its own width when wider), so a finger finds it while it keeps its small look
 * and its place (a pseudo-element: nothing around it moves). A tap there is the button's (a pseudo-element
 * hits as its element). So the button is `relative` there: place one in a wrapper, not by `absolute`.
 * Its neighbours keep their distance: a control within 8 px above or below it (12 px for a `link`, only its
 * text high), or 8 px beside a narrow one, would be under its box (app/AGENTS.md › Spacing). With a mouse nothing changes.
 */
export const SMALL_HIT =
  'pointer-coarse:relative pointer-coarse:after:absolute pointer-coarse:after:top-1/2 pointer-coarse:after:left-1/2 pointer-coarse:after:h-10 pointer-coarse:after:w-full pointer-coarse:after:min-w-10 pointer-coarse:after:-translate-1/2'

/** A control that is not a sized Button (a section's heading toggle) at least as tall as the `md` control size
 *  (40 px) where the main pointer is a finger (`TOUCH_QUERY`); with a mouse it keeps its own height. */
export const TOUCH_MIN_HEIGHT = 'pointer-coarse:min-h-10'

const buttonVariants = cva(
  `inline-flex shrink-0 items-center justify-center gap-2 rounded-md font-medium whitespace-nowrap ${base} [&_svg]:size-4 [&_svg]:shrink-0`,
  {
    variants: {
      variant: {
        primary: 'bg-accent text-accent-fg hover:bg-accent-hover',
        secondary: 'bg-surface-muted text-fg hover:bg-border',
        outline: 'border border-border bg-surface text-fg hover:bg-surface-muted',
        danger: 'bg-danger text-danger-fg hover:bg-danger-hover',
        ghost: 'text-fg-muted hover:bg-surface-muted hover:text-fg',
        approve: 'bg-success text-success-fg hover:bg-success-hover',
        /** One of a set to pick from, a row of its own (`aria-checked` marks the picked ones). */
        option:
          'h-auto justify-start border border-border bg-surface px-3 py-2 text-left font-normal whitespace-normal text-fg hover:bg-surface-muted aria-checked:border-accent aria-checked:bg-surface-muted',
        /** Inline, in running text. */
        link: `h-auto px-0 underline hover:text-accent ${SMALL_HIT}`,
      },
      size: {
        /** Small text (Send now, Resend, Retry): drawn 24 px high, but on a touch screen it is a 40 px target all the
         *  same (`SMALL_HIT`). */
        xs: `h-6 px-1.5 text-xs [&_svg]:size-3 ${SMALL_HIT}`,
        sm: 'h-8 px-3 text-sm',
        md: 'h-10 px-4 text-sm',
        lg: 'h-12 px-5 text-base',
        icon: 'size-10',
        'icon-sm': 'size-8',
        'icon-xs': 'size-6 [&_svg]:size-3.5',
        /** A key of the key pad: a column's width, machine text; pressed while `data-held` (a computer's
         *  keyboard driving it). */
        key: 'h-9 touch-none px-0 font-mono text-xs select-none data-held:bg-border [&_svg]:size-4',
      },
      /** Over other content (a button floating at a view's edge). */
      floating: { true: 'shadow-card' },
      /** A round button (in a capsule). */
      round: { true: 'rounded-full' },
      /** Its text's tone, over the variant's: on (accent), off-ish (muted), destructive (danger). */
      tone: { accent: 'text-accent', muted: 'text-fg-muted', danger: 'text-danger' },
      /** Its label is machine text (a path). */
      code: { true: 'font-mono' },
    },
    defaultVariants: { variant: 'primary', size: 'md' },
  },
)

/** A control's size, the app's two (app/AGENTS.md › Spacing): `sm` 32 px, `md` 40 px (a touch target).
 *  Components that come in both take `size: ControlSize`, never a boolean or a scale of their own. */
export type ControlSize = 'sm' | 'md'

/** An icon button's `size` for each control size. */
export const ICON_BUTTON_SIZE = { sm: 'icon-sm', md: 'icon' } as const satisfies Record<ControlSize, ButtonProps['size']>

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, Omit<VariantProps<typeof buttonVariants>, 'variant'> {
  /** `plain`: no look of its own, for a button that wraps custom content whose look comes from other
   *  primitives (a row, a thumbnail, a chip): only focus and disabled. */
  variant?: VariantProps<typeof buttonVariants>['variant'] | 'plain'
  asChild?: boolean
  ref?: Ref<HTMLButtonElement>
}

export function Button({ className, variant, size, floating, round, tone, code, asChild = false, type = 'button', ...props }: ButtonProps) {
  const Comp = asChild ? Slot : 'button'
  const look = variant === 'plain' ? base : buttonVariants({ variant, size, floating, round, tone, code })
  return <Comp type={asChild ? undefined : type} className={cn(look, className)} {...props} />
}
