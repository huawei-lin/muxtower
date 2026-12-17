import { cva } from 'class-variance-authority'

/** A list's row (a session): its link, padded, its avatar beside its lines, grounded on hover and focus (what
 *  stands on the same muted ground inside it turns a step darker: `group/row`) (`--row-ground` says which ground, for a mark ringed in it: `StatusSquare`). */
export const listRow = cva(
  'group/row flex items-center gap-3 px-3 py-3 outline-none hover:bg-surface-muted hover:[--row-ground:var(--color-surface-muted)] focus-visible:bg-surface-muted focus-visible:[--row-ground:var(--color-surface-muted)] sm:px-4',
)

/** What a row holds under its text (quick actions, side chats, forks): lined up with the text, past the
 *  row's avatar (40 px and the row's gap). */
export const listRowBelow = 'px-3 pb-3 pl-16 sm:px-4 sm:pl-[4.25rem]'

/** A tab of a small set (`role="tab"`): the selected one raised on its own ground. */
export const tab = cva(
  'flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-sm text-fg-muted aria-selected:bg-surface aria-selected:text-fg aria-selected:shadow-card [&_svg]:size-4',
)

/** A row of chips that scrolls sideways under a pane's header, reaching its edges (`outer` on the nav,
 *  `inner` on the scroller). */
export const bleedRow = { outer: '-mx-3 sm:-mx-4', inner: 'px-3 sm:px-4' } as const
