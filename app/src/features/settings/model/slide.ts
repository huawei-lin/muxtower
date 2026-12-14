import { slideTransition } from '@/components/ui/slide-page'

/** How deep a settings address is: the home 0, a category 1, a sub-page or a machine 2; elsewhere null. */
export function depthOf(pathname: string): number | null {
  const parts = pathname.split('/').filter(Boolean)
  const at = parts.indexOf('settings')
  if (at < 0) return null
  return Math.min(parts.length - at - 1, 2)
}

/**
 * The view transition of a link between settings pages (`SlidePage`): deeper slides in (push), shallower slides
 * out (pop), a sibling (another category) swaps. From or to another page of the app, none. Given to each
 * settings link (`viewTransition`), never as the router's default: elsewhere the app does not slide.
 */
/** What a navigation's types are worked out from (the router's `ViewTransitionOptions`, the part used here). */
interface Change {
  fromLocation?: { pathname: string }
  toLocation: { pathname: string }
}

export const SETTINGS_SLIDE = {
  types: ({ fromLocation, toLocation }: Change): string[] | false => {
    const from = fromLocation ? depthOf(fromLocation.pathname) : null
    const to = depthOf(toLocation.pathname)
    if (from === null || to === null) return false
    const slide = slideTransition(from, to)
    return slide ? slide.types : false
  },
}
