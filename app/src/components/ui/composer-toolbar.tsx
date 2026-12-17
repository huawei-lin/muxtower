import { cva } from 'class-variance-authority'
import { createContext, useCallback, useContext, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button, type ButtonProps, type ControlSize } from './button'
import { FitWithin } from './cross-fade-text'
import { usePresenceWidth } from './presence'

/**
 * The composer's toolbar (beside the text in one row, or under it in two): every control in it is one height, the
 * height of its `ControlSize`, buttons and chips alike: 40 px where the main pointer is a finger (`md`), 34 px
 * with a mouse (`sm`, a little taller here than elsewhere's 32: the box's own row). The size is the toolbar's,
 * given to what is inside it (`useToolbarSize`), so no control takes a height of its own and none can drift.
 * Icon buttons are round at that size; chips are pills at that height.
 */
export const TOOLBAR_HEIGHT = { md: 'h-10', sm: 'h-[2.125rem]' } as const satisfies Record<ControlSize, string>
const SQUARE = { md: 'size-10', sm: 'size-[2.125rem]' } as const satisfies Record<ControlSize, string>

const ToolbarSize = createContext<ControlSize>('md')

/** The size the toolbar gives what is in it. */
export const useToolbarSize = () => useContext(ToolbarSize)

/** The composer's rows: `one`, every control and the text side by side; `two`, the text on top and the toolbar
 *  under it (the text needs more than a line, or a chip shows). */
export type ComposerRows = 'one' | 'two'

/** Gives what is inside it (the composer's controls) the toolbar's size. */
export function ComposerSize({ size, children }: { size: ControlSize; children: ReactNode }) {
  return <ToolbarSize.Provider value={size}>{children}</ToolbarSize.Provider>
}

/** The toolbar's spacing: `gap-1` between its controls, except within an icon run. A ghost icon button is a 20 px
 *  icon in a 40 px target, so under a finger two side by side with the gap read further apart than an icon is
 *  wide: there, run members (`data-toolbar-run`, `RUN_OUT`) next to each other abut, their targets touching and
 *  their icons one icon apart; everything else (a chip, a pill, Send, the text beside the group) keeps the gap.
 *  With a mouse (34 px), the gap everywhere.
 *
 *  Under a finger the gap is a margin before each control, so it can be zero between two run members alone. A
 *  margin rule sees siblings that are not displayed, which a gap skips, so one that `usePresenceWidth` has hidden
 *  (`data-gone`) is never a run member, a gone one between two run members still lets them abut, and a gone first
 *  control leaves no margin before the next. Two or more gone controls in a row are not looked past: no order of
 *  the toolbar has them (each side has one control that comes and goes, Live's toggle or its chip). */
const SPACING = [
  'gap-1 pointer-coarse:gap-0 pointer-coarse:[&>*+*]:ms-1',
  'pointer-coarse:[&>[data-toolbar-run]:not([data-gone])+[data-toolbar-run]:not([data-gone])]:ms-0',
  'pointer-coarse:[&>[data-toolbar-run]:not([data-gone])+[data-gone]+[data-toolbar-run]:not([data-gone])]:ms-0',
  'pointer-coarse:[&>[data-gone]:first-child+*]:ms-0',
].join(' ')

const group = cva(cn('flex min-w-0 items-center', SPACING), {
  variants: {
    side: { lead: '', end: 'shrink-0' },
    rows: { one: 'order-2', two: 'order-3' },
  },
  compoundVariants: [
    { side: 'lead', rows: 'two', className: 'flex-1' }, // the chips' room: they shrink, the end stays whole
    { side: 'lead', rows: 'one', className: 'shrink-0' },
    { side: 'end', rows: 'one', className: 'order-4' },
    { side: 'end', rows: 'two', className: 'order-4 ml-auto' },
  ],
})

/** One side of the toolbar: `lead` (+, photos, the chips) or `end` (dictate, Live, Send). In one row they stand
 *  either side of the text, in two under it, at the box's bottom: the same elements either way (`order`), so
 *  nothing is mounted anew. */
export function ToolbarGroup({ side, rows, children }: { side: 'lead' | 'end'; rows: ComposerRows; children?: ReactNode }) {
  return (
    <div data-toolbar-group={side} className={group({ side, rows })}>
      {children}
    </div>
  )
}

/** The `ToolbarButton` variants outside an icon run (`SPACING`): a filled ground is a shape of its own (Send),
 *  not an icon alone. `secondary` is filled too but stays in, on purpose: it is + while its panel shows, and
 *  leaving the run there would move Photos by the gap each time + is tapped. */
const RUN_OUT: ReadonlySet<ButtonProps['variant']> = new Set(['primary', 'danger', 'approve'])

/** A round icon button of the toolbar (+, photos, dictate, Live, Send); one of an icon run unless `RUN_OUT`. */
export function ToolbarButton({ className, variant = 'ghost', ...props }: Omit<ButtonProps, 'size' | 'round'>) {
  const size = useToolbarSize()
  return (
    <Button
      data-toolbar-control=""
      data-toolbar-run={RUN_OUT.has(variant) ? undefined : ''}
      variant={variant}
      size="icon"
      round
      className={cn(SQUARE[size], 'shrink-0', className)}
      {...props}
    />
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

// Its ground eases between tones; its width follows its content and it comes and goes (`usePresenceWidth`).
const MOTION =
  'transition-[width,opacity,scale,background-color,color] duration-[280ms] ease-settle motion-reduce:transition-[opacity,background-color,color]'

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
 *  with its mute and pause. Its width eases to what it holds, so new words or controls never make it jump; it
 *  fades and grows in when it comes (`appear`), and out when `present` turns false (its owner unmounts it
 *  after `PRESENCE_MS`; meanwhile it takes no input). */
export function ToolbarChip({
  tone,
  present = true,
  appear = false,
  className,
  children,
  ...props
}: HTMLAttributes<HTMLDivElement> & {
  tone?: 'accent' | 'muted'
  present?: boolean
  /** Just asked for (Live just turned on): it comes in animated; else, mounted, it is simply there. */
  appear?: boolean
}) {
  const size = useToolbarSize()
  const outer = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  usePresenceWidth(outer, inner, present, appear)
  // The chip as state too, for the words inside it (`FitWithin`): set once it is in the page.
  const [box, setBox] = useState<HTMLDivElement | null>(null)
  const place = useCallback((node: HTMLDivElement | null) => {
    outer.current = node
    setBox(node)
  }, [])
  return (
    <div
      ref={place}
      data-toolbar-control=""
      data-present={present}
      inert={!present}
      className={cn(chip({ tone }), TOOLBAR_HEIGHT[size], MOTION, className)}
      {...props}
    >
      <div ref={inner} className="inline-flex h-full w-max max-w-full min-w-0 items-center overflow-hidden">
        {/* Words inside that shorten when cut measure their room in the chip (`CrossFadeText`). */}
        <FitWithin.Provider value={box}>{children}</FitWithin.Provider>
      </div>
    </div>
  )
}

/** A place in the toolbar for a control that comes and goes (Live's toggle while Live is off): it grows from
 *  nothing and shrinks back, fading, so the controls beside it slide instead of jumping. Gone, it is not
 *  displayed, takes no input and is hidden from assistive technology; a page opened without it never shows it
 *  coming in. Holding a `ToolbarButton` (`icon`), it is one of an icon run. */
export function ToolbarSlot({ present, icon = false, children }: { present: boolean; icon?: boolean; children: ReactNode }) {
  const outer = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  usePresenceWidth(outer, inner, present)
  return (
    <div
      ref={outer}
      data-toolbar-run={icon ? '' : undefined}
      inert={!present}
      aria-hidden={!present || undefined}
      className={cn('inline-flex shrink-0 overflow-hidden', MOTION)}
    >
      <div ref={inner} className="inline-flex w-max">
        {children}
      </div>
    </div>
  )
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
