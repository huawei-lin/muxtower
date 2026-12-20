import { useEffect, type RefObject } from 'react'

/** Set on `<html>` while a press that started inside a scope lasts; `styles/tokens.css` then makes the page
 *  unselectable but for that scope. */
export const SELECTING_ATTR = 'data-selecting'
/** Set on the scope the press started in, while it lasts. */
export const SELECTING_IN_ATTR = 'data-selecting-in'

/** Keeps a selection dragged out inside `scope` there: while a mouse or pen press that started in it lasts
 *  (a drag, a double or triple click), everything else on the page is unselectable, so a drag past the
 *  scope's edge (into the session list beside the conversation) ends at its edge instead of taking the
 *  list's text, and a triple click's paragraph ends inside it, not in the message box after it. Let go,
 *  the page is as it was: the rest stays selectable on its own, and what was selected stays selected (copy
 *  works as ever). A finger's selection (a long press, then the browser's handles) is the browser's.
 *
 *  The scope may be a `display: contents` element (the session's views are): it has no box, but its
 *  user-select still reaches what it holds, as `auto` takes the parent's `none` or `text`. `scope.current` is
 *  read on each press, so a ref attached later (or to another element) still contains the next one. A drag
 *  of the selected text itself (dragstart) ends it too: after its drop no pointerup may come (Safari). */
export function useContainSelection(scope: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const root = document.documentElement
    let held: HTMLElement | null = null // the scope marked for the press under way
    const end = () => {
      if (!held) return
      held.removeAttribute(SELECTING_IN_ATTR)
      root.removeAttribute(SELECTING_ATTR)
      held = null
    }
    const down = (e: PointerEvent) => {
      const el = scope.current
      if (!el || e.button !== 0 || e.pointerType === 'touch' || !(e.target instanceof Node) || !el.contains(e.target)) return
      end()
      held = el
      el.setAttribute(SELECTING_IN_ATTR, '')
      root.setAttribute(SELECTING_ATTR, '')
    }
    // Captured: set before the press's default action starts the selection, whatever stops its bubbling.
    document.addEventListener('pointerdown', down, { capture: true, passive: true })
    document.addEventListener('pointerup', end, true)
    document.addEventListener('pointercancel', end, true)
    document.addEventListener('dragstart', end, true)
    document.addEventListener('dragend', end, true)
    window.addEventListener('blur', end)
    return () => {
      end()
      document.removeEventListener('pointerdown', down, true)
      document.removeEventListener('pointerup', end, true)
      document.removeEventListener('pointercancel', end, true)
      document.removeEventListener('dragstart', end, true)
      document.removeEventListener('dragend', end, true)
      window.removeEventListener('blur', end)
    }
  }, [scope])
}
