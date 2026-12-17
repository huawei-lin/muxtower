/**
 * Web fonts and what is measured in them. Code that decides from a text's measured size (its scroll width or
 * height against a fixed or clamped box, or a px width written back from a measure) measures again here as well
 * as on a resize: a font arriving changes the text, not the box, so a ResizeObserver on the box never hears of it.
 */

/** Calls `then` whenever web fonts finish loading (and once they are ready, if some are still loading now),
 *  until the returned function is called: text measured in a fallback font is measured again in its own. */
export function onFontsLoaded(then: () => void): () => void {
  const fonts = typeof document === 'undefined' ? undefined : document.fonts
  if (!fonts?.addEventListener) return () => {}
  let live = true
  const call = () => void (live && then())
  fonts.addEventListener('loadingdone', call)
  if (fonts.status === 'loading') void fonts.ready.then(call)
  return () => {
    live = false
    fonts.removeEventListener('loadingdone', call)
  }
}
