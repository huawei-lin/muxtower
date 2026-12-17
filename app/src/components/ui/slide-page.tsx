import type { ReactNode } from 'react'

/** The view-transition name of a settings page's content pane: what slides (tokens.css, `settings-page`). */
export const SLIDE_PAGE = 'settings-page'

/**
 * A settings page's content pane, the one part that slides when a settings page opens a deeper one (push: in
 * from the end) or goes back (pop: out to the end), over 300 ms with a slight spring; the header and the rest
 * stay. The navigation says which with `slideTransition`. Where view transitions are supported but their types
 * are not (`:active-view-transition-type`), the page gets the root's 200 ms crossfade; with no view transitions
 * at all it swaps at once; under reduced motion nothing slides (tokens.css). One per page: a view-transition name
 * must be unique in the document, so two on one page would spoil the transition.
 */
export function SlidePage({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col" style={{ viewTransitionName: SLIDE_PAGE }}>
      {children}
    </div>
  )
}

/** A navigation's view transition between settings pages, by their depths (the overview 0, a group 1, a
 *  runtime under it 2): deeper is a push, shallower a pop; the same depth (a sibling) none: it swaps. */
export function slideTransition(fromDepth: number, toDepth: number): { types: string[] } | false {
  if (toDepth > fromDepth) return { types: ['slide-push'] }
  if (toDepth < fromDepth) return { types: ['slide-pop'] }
  return false
}
