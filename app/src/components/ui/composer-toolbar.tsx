import { cva } from 'class-variance-authority'
import { createContext, useContext, type HTMLAttributes, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { Button, type ButtonProps, type ControlSize } from './button'

/**
 * The composer's toolbar (the row at the bottom of the message box): every control in it is one height, the
 * height of its `ControlSize`, buttons and chips alike: 40 px where the main pointer is a finger (`md`), 34 px
 * with a mouse (`sm`, a little taller here than elsewhere's 32: the box's own row). The size is the toolbar's,
 * given to what is inside it (`useToolbarSize`), so no control takes a height of its own and none can drift.
 * Icon buttons are round at that size; chips are pills at that height.
 */
export const TOOLBAR_HEIGHT = { md: 'h-10', sm: 'h-[2.125rem]' } as const satisfies Record<ControlSize, string>
const SQUARE = { md: 'size-10', sm: 'size-[2.125rem]' } as const satisfies Record<ControlSize, string>

const ToolbarSize = createContext<ControlSize>('md')

/** The toolbar's size where it is: the control size for the main pointer (a finger `md`, a mouse `sm`). */
export function useComposerSize(): ControlSize {
  return useMediaQuery(TOUCH_QUERY) ? 'md' : 'sm'
}

/** The size the toolbar gives what is in it. */
export const useToolbarSize = () => useContext(ToolbarSize)

/** The toolbar row: its controls left (`children`) and right (`end`), the room between them empty. */
export function ComposerToolbar({ size, children, end }: { size: ControlSize; children?: ReactNode; end?: ReactNode }) {
  return (
    <ToolbarSize.Provider value={size}>
      <div data-component="composer toolbar" className="flex min-w-0 items-center gap-1">
        <div className="flex min-w-0 flex-1 items-center gap-1">{children}</div>
        <div className="flex shrink-0 items-center gap-1">{end}</div>
      </div>
    </ToolbarSize.Provider>
  )
}

/** A round icon button of the toolbar (+, photos, dictate, Live, Send). */
export function ToolbarButton({ className, variant = 'ghost', ...props }: Omit<ButtonProps, 'size' | 'round'>) {
  const size = useToolbarSize()
  return (
    <Button data-toolbar-control="" variant={variant} size="icon" round className={cn(SQUARE[size], 'shrink-0', className)} {...props} />
  )
}

/** A pill-shaped button of the toolbar with words (Send now, Uploading…). */
export function ToolbarPill({ className, variant = 'secondary', ...props }: Omit<ButtonProps, 'size' | 'round'>) {
  const size = useToolbarSize()
  return (
    <Button
      data-toolbar-control=""
      variant={variant}
      size="sm"
      round
      className={cn(TOOLBAR_HEIGHT[size], 'min-w-0 shrink px-3', className)}
      {...props}
    />
  )
}

const chip = cva('inline-flex min-w-0 shrink items-center overflow-hidden rounded-full text-sm', {
  variants: {
    tone: {
      /** On, and writing (Live): the accent's tint. */
      accent: 'bg-accent-soft text-accent',
      /** On, holding back (Live paused): muted. */
      muted: 'bg-surface-muted text-fg-muted',
    },
  },
  defaultVariants: { tone: 'accent' },
})

/** A chip of the toolbar: a pill at the toolbar's height holding a few controls (`ChipButton`), e.g. Live
 *  with its mute and pause. */
export function ToolbarChip({ tone, className, ...props }: HTMLAttributes<HTMLDivElement> & { tone?: 'accent' | 'muted' }) {
  const size = useToolbarSize()
  return <div data-toolbar-control="" className={cn(chip({ tone }), TOOLBAR_HEIGHT[size], className)} {...props} />
}

/** A button inside a `ToolbarChip`, the chip's full height: round with an icon alone (`icon`), else its words. */
export function ChipButton({ icon = false, className, ...props }: Omit<ButtonProps, 'size' | 'round' | 'variant'> & { icon?: boolean }) {
  const size = useToolbarSize()
  return (
    <Button
      variant="plain"
      className={cn(
        'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-full text-current hover:bg-border/60 [&_svg]:size-4 [&_svg]:shrink-0',
        icon ? SQUARE[size] : cn(TOOLBAR_HEIGHT[size], 'min-w-0 shrink px-3'),
        className,
      )}
      {...props}
    />
  )
}
