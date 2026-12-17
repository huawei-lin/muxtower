import type { Page } from '@playwright/test'

/**
 * The web font late (a slow link): Inter's file held until `release`, and meanwhile a fallback much narrower
 * than Inter (the app's own JetBrains Mono at half size: on every machine, unlike a system font, and narrower,
 * as a desktop's own sans can be). Call before the page is opened; after it, `fallback()` once the page has
 * loaded (the fallback in, so what is measured is measured in it), then `release()` to let Inter in.
 */
export async function holdWebFont(page: Page) {
  let letGo = () => {}
  const held = new Promise<void>((go) => (letGo = go))
  await page.route(/InterVariable[^/]*\.woff2/, async (route) => {
    await held
    await route.continue()
  })
  await page.addInitScript(() =>
    document.addEventListener('DOMContentLoaded', () => {
      const style = document.createElement('style')
      style.textContent = `@font-face { font-family: 'Narrow fallback'; src: url('/src/assets/fonts/JetBrainsMono-Regular.woff2'); size-adjust: 50% }
        html:root { --font-sans: 'Inter', 'Narrow fallback', sans-serif }`
      document.head.append(style)
    }),
  )
  return {
    fallback: () => page.evaluate(() => document.fonts.load("14px 'Narrow fallback'")).then(() => undefined),
    interIn: () => page.evaluate(() => document.fonts.check('14px Inter')),
    release: async () => {
      letGo()
      await page.evaluate(() => document.fonts.load('14px Inter'))
    },
  }
}
