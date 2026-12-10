import { cva } from 'class-variance-authority'
import { focusWithinRing } from './styles'

/** The composer: one rounded box holding everything, the same padding on every side. `rows`: in one row the
 *  toolbar's two sides stand either side of the text; in two the text is on top (full width, growing upward)
 *  and the toolbar at the bottom. What the message quotes, its pictures and a note go above either. One flex
 *  box that wraps, its children placed by `order`: the text area stays the same element as the rows change,
 *  so focus, the caret and an input method's composition are untouched. `glow`: the words just landed in it
 *  (Live). */
export const composerField = cva(
  `flex min-w-0 flex-wrap items-end gap-1.5 rounded-2xl border bg-surface p-1.5 transition-colors duration-500 ${focusWithinRing}`,
  {
    variants: {
      glow: { true: 'border-accent ring-2 ring-accent/40', false: 'border-border' },
      rows: { one: '', two: 'items-center' },
    },
    defaultVariants: { glow: false, rows: 'one' },
  },
)

/** What stands above the text and the toolbar, the box's full width: a note, pictures, quotes. */
export const composerTop = 'order-1 flex w-full min-w-0 flex-col gap-1.5'

/** The message box's text. In one row, as high as the controls beside it (`size`), one line centred in it; in
 *  two, the box's full width, no blank above or below the text but the box's padding, growing upward with what
 *  is typed up to ten lines (the toolbar stays at the bottom). Empty, it is never taller than a line: a long
 *  placeholder does not grow it. On a bare Textarea. */
export const composerText = cva('max-h-40 field-sizing-content px-1.5 leading-6 placeholder:whitespace-nowrap', {
  variants: {
    rows: { one: 'order-3 min-w-0 flex-1 basis-0', two: 'order-2 min-h-0 w-full basis-full py-1' },
    size: { md: '', sm: '' },
  },
  compoundVariants: [
    { rows: 'one', size: 'md', className: 'min-h-10 py-2 placeholder-shown:max-h-10 placeholder-shown:overflow-hidden' },
    {
      rows: 'one',
      size: 'sm',
      className: 'min-h-[2.125rem] py-[5px] placeholder-shown:max-h-[2.125rem] placeholder-shown:overflow-hidden',
    },
  ],
})

/** A quiet line at the top of the composer (what happens to every message here, with what can be done). */
export const composerNoteLine = 'flex min-w-0 items-center gap-2 px-1.5 text-sm text-fg-muted pointer-coarse:min-h-6'
