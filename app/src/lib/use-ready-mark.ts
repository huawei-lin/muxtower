import { useEffect } from 'react'

/** The attribute on `<html>` saying the app's first meaningful paint is done. */
export const READY_ATTRIBUTE = 'data-app-ready'

/**
 * Marks `<html>` with `data-app-ready` once `ready` is first true, after that render is committed; never
 * takes it away. The root sets it when the shell is drawn with the first sessions of every daemon paired at
 * that moment in (with none paired, at once: the onboarding page is the first paint then):
 * the one signal something waiting for the app's first page (the e2e's `openDemo`) waits for, instead of
 * guessing an element per page. It says nothing to the reader and changes no style.
 */
export function useReadyMark(ready: boolean) {
  useEffect(() => {
    if (ready) document.documentElement.setAttribute(READY_ATTRIBUTE, '')
  }, [ready])
}
