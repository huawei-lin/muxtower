import type { Page } from '@playwright/test'

/** Until what the page is easing has come to rest: no box mid-presence (`data-easing`, set by
 *  `usePresenceWidth` while a width eases, and while a leaving box is still displayed) and no transition or
 *  animation running, unless it never ends (a spinner). Geometry measured after a state change waits for it:
 *  a control mid-scale (0.96 as it comes or goes) is not its own size yet. */
export async function settled(page: Page) {
  await page.waitForFunction(
    () =>
      document.querySelectorAll('[data-easing]').length === 0 &&
      document.getAnimations().every((a) => a.playState !== 'running' || a.effect?.getComputedTiming().iterations === Infinity),
    undefined,
    { timeout: 10_000 },
  )
}
