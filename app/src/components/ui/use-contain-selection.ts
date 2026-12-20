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
 *  works as ever). A finger's selection (a long press, then the browser's handles) is the browser's. */
export function useContainSelection(scope: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = scope.current
    if (!el) return
    const root = document.documentElement
    const end = () => {
      if (!el.hasAttribute(SELECTING_IN_ATTR)) return
      el.removeAttribute(SELECTING_IN_ATTR)
      root.removeAttribute(SELECTING_ATTR)
    }
    const down = (e: PointerEvent) => {
      if (e.button !== 0 || e.pointerType === 'touch' || !(e.target instanceof Node) || !el.contains(e.target)) return
      el.setAttribute(SELECTING_IN_ATTR, '')
      root.setAttribute(SELECTING_ATTR, '')
    }
    // Captured: set before the press's default action starts the selection, whatever stops its bubbling.
    document.addEventListener('pointerdown', down, { capture: true, passive: true })
    document.addEventListener('pointerup', end, true)
    document.addEventListener('pointercancel', end, true)
    window.addEventListener('blur', end)
    return () => {
      end()
      document.removeEventListener('pointerdown', down, true)
      document.removeEventListener('pointerup', end, true)
      document.removeEventListener('pointercancel', end, true)
      window.removeEventListener('blur', end)
    }
  }, [scope])
}
