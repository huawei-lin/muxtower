import { cva } from 'class-variance-authority'
import { focusWithinRing } from './styles'

/** The composer: one rounded box holding everything, the same padding on every side: what a message quotes
 *  and its pictures on top, then what is typed, then the toolbar (`ComposerToolbar`) at its bottom. Nothing of
 *  the composer sits outside it. `glow`: the words just landed in it (Live). */
export const composerField = cva(
  `flex min-w-0 flex-col gap-1.5 rounded-2xl border bg-surface p-1.5 transition-colors duration-500 ${focusWithinRing}`,
  { variants: { glow: { true: 'border-accent ring-2 ring-accent/40', false: 'border-border' } }, defaultVariants: { glow: false } },
)

/** The message box's text: one line high, no blank above or below it but the box's padding, growing with
 *  what is typed up to ten lines (upward: the toolbar stays at the box's bottom). Its words start where the
 *  toolbar's first control does, give or take its inset. On a bare Textarea. */
export const composerText = 'max-h-40 min-h-0 field-sizing-content px-1.5 py-1 leading-6'

/** A quiet line at the top of the composer (what happens to every message here, with what can be done). */
export const composerNoteLine = 'flex min-w-0 items-center gap-2 px-1.5 text-sm text-fg-muted pointer-coarse:min-h-6'
