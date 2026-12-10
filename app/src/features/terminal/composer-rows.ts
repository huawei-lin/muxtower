import type { ComposerRows } from '@/components/ui/composer-toolbar'

/** How many characters shorter than where it wrapped the text must be before the box goes back to one row: in
 *  two rows the text is wider than in one, so a line that fits there may not fit beside the controls. */
export const SLACK = 4

export type RowState = { rows: ComposerRows; wrappedAt: number }

/** One row or two for what is typed (a chip showing is two rows whatever is typed: the caller's).
 *  `lines`: how many lines the text takes where it is now (measured: its content's height over its line's);
 *  `length`: its length. One row goes to two as soon as the text takes a second line, and remembers its length
 *  then; two go back to one only once the text is empty, or fits a line and is `SLACK` characters shorter than
 *  where it wrapped: no flicker at the boundary, as the width changes with the rows. */
export function nextRows(state: RowState, lines: number, length: number): RowState {
  if (state.rows === 'one') return lines > 1 ? { rows: 'two', wrappedAt: length } : state
  if (length === 0 || (lines <= 1 && length <= state.wrappedAt - SLACK)) return { rows: 'one', wrappedAt: state.wrappedAt }
  return state
}

/** The lines a text area's content takes: its content's height (its scroll height less its padding) over its
 *  line height; an empty one is one line, whatever its placeholder. */
export function linesOf(el: HTMLTextAreaElement): number {
  if (!el.value) return 1
  const style = getComputedStyle(el)
  const line = parseFloat(style.lineHeight)
  if (!line) return el.value.includes('\n') ? 2 : 1
  const content = el.scrollHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom)
  return Math.max(1, Math.round(content / line))
}
