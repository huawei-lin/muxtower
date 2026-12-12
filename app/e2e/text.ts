import { expect, type Locator } from '@playwright/test'

/**
 * Its words whole: their drawn width (a range over its text) no wider than the box that holds them, to a hundredth
 * of a pixel. `scrollWidth <= clientWidth` cannot say so: both round to whole pixels, and 27.08 px of words in a
 * 27 px box (shown "Li…") reads 27 <= 27. Polled: called after a change, it waits for the box to settle.
 */
export async function expectWhole(locator: Locator) {
  const overflow = () =>
    locator.evaluate((el) => {
      const words = document.createRange()
      words.selectNodeContents(el)
      return words.getBoundingClientRect().width - el.getBoundingClientRect().width
    })
  await expect.poll(overflow, { message: 'its words overflow it by (px)' }).toBeLessThanOrEqual(0.01)
}
