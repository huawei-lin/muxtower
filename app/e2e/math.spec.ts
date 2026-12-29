import { expect, test } from '@playwright/test'

// Scrollbars that take room where the system has them (a mouse on macOS, Windows): Playwright hides them by default.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } })

for (const width of [1280, 375]) {
  test(`only a formula wider than its line gets a scrollbar (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1300 })
    await page.goto('/e2e/math.html')
    await expect(page.locator('.katex').first()).toBeVisible()
    await page.evaluate(() => document.fonts.ready)
    // Measured in KaTeX's own fonts, not a fallback.
    expect(await page.evaluate(() => document.fonts.check('16px KaTeX_Math'))).toBe(true)
    const boxes = await page.locator('.overflow-x-auto').evaluateAll((all) =>
      (all as HTMLElement[]).map((el) => ({
        what: el.querySelector('annotation')?.textContent?.trim().slice(0, 40),
        long: !el.querySelector('table') && (el.querySelector('annotation')?.textContent?.length ?? 0) > 200,
        across: el.scrollWidth > el.clientWidth,
        down: el.scrollHeight > el.clientHeight,
      })),
    )
    expect(boxes.filter((b) => b.long)).toHaveLength(2)
    expect(boxes.length).toBeGreaterThan(50)
    expect(boxes.filter((b) => b.down || b.across !== b.long)).toEqual([])

    // Nothing drawn is cut off: letting the strokes out of their boxes changes no pixel. The scrollers are opened in
    // both pictures, as a scroller's text is smoothed differently.
    await page.addStyleTag({ content: '.overflow-x-auto { overflow: visible !important }' })
    const clipped = await page.screenshot()
    await page.addStyleTag({ content: '.overflow-x-auto > span { overflow: visible !important }' })
    expect((await page.screenshot()).equals(clipped)).toBe(true)
  })
}
